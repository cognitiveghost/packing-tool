# Standard library imports
# Data persistence and utilities
import copy
import json

# Local imports
import logging
import os
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Type hints for better code documentation
from typing import Any

# Third-party imports for data processing
import pandas as pd  # Excel file handling and data manipulation

# Qt framework for signals/slots pattern
from PySide6.QtCore import QObject, Signal

from packing_tool.async_state_writer import AsyncStateWriter
from packing_tool.exceptions import PackingListInvalidError, PackingStateUnreadableError
from packing_tool.session_stats import courier_totals, orders_by_worker
from packing_tool.skip_reasons import clean_reason
from packing_tool.timing import timed
from shared.atomic_write import atomic_write_json
from shared.i18n import _

# Initialize module-level logger
logger = logging.getLogger(__name__)

# A failed state write is tried again this often until it lands.
SAVE_RETRY_SECONDS = 5.0
# A takeover needs our heartbeat (every 60 s) to be 120 s old, so ownership
# confirmed more recently than this cannot have changed hands.
OWNER_CHECK_SECONDS = 30.0

# Required columns in the Excel packing list
# These columns are mandatory for the application to function correctly
# - Order_Number: Unique identifier for each order
# - SKU: Product stock keeping unit code
# - Product_Name: Human-readable product description
# - Quantity: Number of items to pack for this SKU in this order
# - Courier: Shipping courier name (e.g., "PostOne", "Speedy", "DHL")
REQUIRED_COLUMNS = ['Order_Number', 'SKU', 'Product_Name', 'Quantity', 'Courier']


def normalize_sku(sku: Any) -> str:
    """
    Normalizes an SKU for consistent comparison across different input sources.

    This normalization is essential for small warehouse operations where SKUs/barcodes
    can come from multiple sources with inconsistent formatting:
    - Manual Excel entry: may include spaces, dashes, parentheses
    - Barcode scanners: may add prefixes/suffixes depending on configuration
    - Different suppliers: varying formatting conventions
    - Copy-paste from supplier websites: may include special characters

    The normalization algorithm:
    1. Convert to string (handles numeric SKUs like "12345")
    2. Remove all non-alphanumeric characters (spaces, dashes, dots, etc.)
    3. Convert to lowercase (handles case-insensitive matching)

    Examples:
        "SKU-123-A" -> "sku123a"
        "7290 0186 6410 0" -> "72900186641100"
        "Product (ABC)" -> "productabc"
        12345 -> "12345"

    Args:
        sku (Any): The SKU to normalize, typically a string or number.
                  Can be Excel cell value (str, int, float)

    Returns:
        str: The normalized SKU string (lowercase alphanumeric only)
    """
    return ''.join(filter(str.isalnum, str(sku))).lower()

def _raw_sku(row: dict) -> str:
    return str(row.get('original_sku', row.get('normalized_sku', ''))).strip()


def _look_alikes(rows: list[dict]) -> set[str]:
    """Normalized SKUs that two differently written SKUs of one order share."""
    seen: dict[str, set[str]] = {}
    for row in rows:
        seen.setdefault(normalize_sku(_raw_sku(row)), set()).add(_raw_sku(row))
    return {key for key, raws in seen.items() if len(raws) > 1}


def _line_key(row: dict, look_alikes: set[str]) -> str:
    """What a line's packed count belongs to: the normalized SKU, or the SKU as
    written where the order has look-alikes ("AB-1" and "AB1")."""
    normalized = normalize_sku(_raw_sku(row))
    return _raw_sku(row) if normalized in look_alikes else normalized


def _separators(order_number: Any) -> str:
    """The marks inside an order number that matching otherwise drops."""
    return ''.join(c for c in str(order_number).strip() if not c.isalnum() and c not in '-_#!')


# Filename for session state persistence
# This file stores packing progress and is saved after every scan
# to enable crash recovery and session restoration
STATE_FILE_NAME = "packing_state.json"
STATE_READ_ATTEMPTS = 3
STATE_READ_RETRY_SECONDS = 0.5

# Filename for session summary (created upon completion)
# This file contains aggregated statistics and performance metrics
# for the completed packing session
SUMMARY_FILE_NAME = "session_summary.json"


LIST_CHECK_SECONDS = 3.0


@dataclass
class ListCheck:
    """What a look at the packing list file found, and what it did to the open order."""

    status: str  # "same", "changed", "withdrawn", "invalid" or "unverified"
    order_changed: bool = False  # the open order has other lines now
    order_dropped: bool = False  # it is not on the list any more
    order_closed: bool = False  # it is packed again, as before the last export
    packed_changed: list[str] = field(default_factory=list)  # packed orders with other lines, not reopened


def _list_contents(orders_data: dict) -> dict:
    """What there is to pack. Notes and tags are left out: they make no order out of date."""
    return {
        number: [(str(i.get('SKU')), str(i.get('Quantity'))) for i in order['items']]
        for number, order in orders_data.items()
    }


def _order_shape(state: list[dict]) -> list[tuple]:
    return [(_raw_sku(r), r['required'], r['row']) for r in state]


def _units_to_take_out(before: list[dict], after: list[dict]) -> dict[str, int]:
    units: Counter = Counter()
    for row in before:
        units[_raw_sku(row)] += row['packed']
    for row in after:
        units[_raw_sku(row)] -= row['packed']
    return {sku: n for sku, n in units.items() if n > 0}


def compute_order_timing_metrics(orders_with_timing: list[dict]) -> dict[str, Any]:
    """
    Compute per-order timing metrics from a list of completed-order dicts.

    Shared by PackerLogic.generate_session_summary (live session, in-memory
    metadata) and the Session Browser's partial-summary builder (incomplete
    session, reconstructed from packing_state.json on disk) — both feed it
    the same order dict shape: duration_seconds, items_count, items,
    time_to_first_scan_seconds, corrections, extra_scans_count,
    unknown_scans_count.

    Does not include orders_per_hour/items_per_hour: those depend on
    duration_seconds and a total-orders/items count that differ by caller.
    """
    durations = [o['duration_seconds'] for o in orders_with_timing if o.get('duration_seconds')]
    avg_time_per_order = round(sum(durations) / len(durations), 1) if durations else 0
    fastest_order_seconds = min(durations) if durations else 0
    slowest_order_seconds = max(durations) if durations else 0

    # Time per unit packed: the timed orders' seconds over their units
    # (AUDIT-03-1). Averaging each scan's offset from its order's start
    # reported about half an order's time instead.
    timed = [o for o in orders_with_timing if o.get('duration_seconds')]
    units = sum(o.get('items_count', 0) for o in timed)
    avg_time_per_item = round(sum(o['duration_seconds'] for o in timed) / units, 1) if units else 0

    all_items = []
    for order in orders_with_timing:
        all_items.extend(order.get('items', []))

    first_scan_latencies = [
        o['time_to_first_scan_seconds']
        for o in orders_with_timing
        if o.get('time_to_first_scan_seconds') is not None
    ]
    avg_time_to_first_scan = (
        round(sum(first_scan_latencies) / len(first_scan_latencies), 1)
        if first_scan_latencies else 0
    )

    total_corrections = sum(o.get('corrections', 0) for o in orders_with_timing)
    total_extra_scans = sum(o.get('extra_scans_count', 0) for o in orders_with_timing)
    total_unknown_scans = sum(o.get('unknown_scans_count', 0) for o in orders_with_timing)
    # Manual and forced confirms both count: every unit packed without a scan.
    total_manual_confirms = sum(
        item.get('quantity', 1)
        for item in all_items
        if item.get('confirmation_method') in ('manual', 'force_confirmed')
    )
    avg_corrections_per_order = (
        round(total_corrections / len(orders_with_timing), 2) if orders_with_timing else 0
    )

    return {
        "avg_time_per_order": avg_time_per_order,
        "avg_time_per_item": avg_time_per_item,
        "fastest_order_seconds": fastest_order_seconds,
        "slowest_order_seconds": slowest_order_seconds,
        "avg_time_to_first_scan": avg_time_to_first_scan,
        "total_corrections": total_corrections,
        "avg_corrections_per_order": avg_corrections_per_order,
        "total_extra_scans": total_extra_scans,
        "total_unknown_scans": total_unknown_scans,
        "total_manual_confirms": total_manual_confirms,
    }

class PackerLogic(QObject):
    """
    Handles the core business logic of the Packer's Assistant application.

    This class is responsible for loading and processing packing lists,
    generating barcodes, managing the state of the packing process (what has
    been packed), and handling the logic for scanning items. It operates
    independently of the UI, communicating changes via Qt signals.

    Attributes:
        item_packed (Signal): A signal emitted when an item is packed, providing
                              real-time progress updates.
        client_id (str): Client identifier for this session
        profile_manager (ProfileManager): Manager for client profiles and SKU mappings
        work_dir (Path): Work directory for this packing list
                        (e.g., Sessions/CLIENT_M/2025-11-10_1/packing/DHL_Orders/)
        barcode_dir (Path): Subdirectory for generated barcodes (work_dir/barcodes/)
        reports_dir (Path): Subdirectory for packing reports (work_dir/reports/)
        packing_list_df (pd.DataFrame): The original, unprocessed DataFrame
                                        loaded from the Excel file.
        processed_df (pd.DataFrame): The DataFrame after column mapping and
                                     validation.
        orders_data (Dict): A dictionary containing details for each order,
                            including its barcode path and item list.
        current_order_number (str | None): The order number currently being packed.
        current_order_state (Dict): The detailed packing state for the current
                                    order (required vs. packed counts for each SKU).
        session_packing_state (Dict): The packing state for the entire session,
                                      including in-progress and completed orders.
        sku_map (Dict[str, str]): Normalized barcode-to-SKU mapping
    """
    item_packed = Signal(str, int, int)  # order_number, packed_count, required_count
    all_orders_complete = Signal()  # Emitted when every order in the session is packed
    save_failed = Signal(bool)  # True: state writes started failing; False: they recovered

    def __init__(self, client_id: str, profile_manager, work_dir: str):
        """
        Initialize PackerLogic instance for a specific client.

        Args:
            client_id: Client identifier (e.g., "M", "R")
            profile_manager: ProfileManager instance for loading/saving SKU mappings
            work_dir: Work directory for this packing list
                     (e.g., Sessions/CLIENT_M/2025-11-10_1/packing/DHL_Orders/)
                     For legacy Excel workflow, this will be the barcodes directory
        """
        super().__init__()

        self.client_id = client_id
        self._list_path: Path | None = None
        self._list_stamp: tuple | None = None
        self._list_reader: threading.Thread | None = None
        self._list_found: list[tuple] = []
        self.list_check: ListCheck | None = None
        self.profile_manager = profile_manager
        self.work_dir = Path(work_dir)

        # Create subdirectories
        # work_dir is packing/{list_name}/ (from Shopify session)
        # Barcode directory exists in session root (created by Shopify Tool)
        self.barcode_dir = self.work_dir.parent.parent / "barcodes"  # ../../../barcodes
        self.reports_dir = self.work_dir / "reports"

        # Ensure reports directory exists (barcodes dir created by Shopify Tool)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

        self.packing_list_df = None
        self.processed_df = None
        self.orders_data = {}
        self._normalized_order_lookup: dict[str, str] = {}
        self._order_collisions: dict[str, list[str]] = {}
        self._total_items: int = 0
        self.current_order_number = None
        self.current_order_state = {}

        # Session metadata (for new state structure)
        self.session_id = None  # Will be set when loading packing list
        self.packing_list_name = None  # Name of the packing list being packed
        self.started_at = None  # Session start timestamp
        self.worker_pc = os.environ.get('COMPUTERNAME', 'Unknown')  # PC name
        # Who is packing now; each completed order records them (set_worker).
        self.worker_id: str | None = None
        self.worker_name: str | None = None

        # Initialize session packing state with new structure
        # This will be populated when loading an existing state or starting new
        self.session_packing_state = {
            'in_progress': {},
            'completed_orders': [],
            'skipped_orders': [],
            'skipped_orders_timing': {},  # order_num -> ISO timestamp of skip
            'skipped_orders_reasons': {},  # order_num -> {"code", "text"}
            # Packed, but no longer on the (rewritten) list: kept so Shopify
            # still hears they were packed, left out of every count.
            'completed_off_list': [],
        }

        # Phase 2b: Order-level timing tracking — initialized BEFORE _load_session_state()
        # so that _load_session_state() can populate them from disk without being overwritten.
        self.current_order_start_time = None  # ISO timestamp when order scanning started
        self.current_order_items_scanned = []  # List of items with scan timestamps
        self.completed_orders_metadata = []  # List of completed orders with timing data

        # Extra items tracking: normalized_sku → extra count (scanned beyond required).
        # Also initialized BEFORE _load_session_state() so crash-recovered extras
        # (from '_current_extras') survive a restart instead of being wiped.
        self.current_extra_items: dict[str, int] = {}

        # Timing, scan records and extras of orders left open (skipped, or the
        # packer left Packer Mode), keyed by order number, so a returning order
        # gets its own back (AUDIT-01-1).
        self._parked_timing: dict[str, dict] = {}

        # Orders reported to the stats at an earlier End session of this list,
        # so ending it again counts only what is new (AUDIT-01-2).
        self.stats_recorded_orders: list[str] = []
        self.run_started_at = datetime.now().astimezone()
        # Seconds a fully packed list lay closed before being opened again.
        self.idle_seconds = 0

        # What changed in the packing list since packing started (AUDIT-01-3).
        self.list_changes: dict[str, int] = {}
        # Packed orders the rewritten list added items to, unpacked again.
        self.reopened_by_list: list[str] = []
        # Reopened orders the list no longer adds anything to: packed again.
        self.restored_by_list: list[str] = []

        # Per-order counters for 1.7 metrics — reset by start_order_packing()
        self.current_order_corrections: int = 0           # cancel_item_scan() events
        self.current_order_extra_scan_count: int = 0      # SKU_EXTRA events
        self.current_order_kept_extras: dict[str, int] = {}  # SKU -> units kept in the box
        self.current_order_unknown_scan_count: int = 0    # SKU_NOT_FOUND events

        # Load SKU mapping from ProfileManager
        self.sku_map = self._load_sku_mapping()

        # Load session state if exists (must come AFTER Phase 2b vars are declared)
        self._load_session_state()

        # Unknown/incorrect scan tracking: raw barcodes that didn't match any SKU
        self.unknown_scans: list[str] = []

        # Write-behind queue: state writes happen in background to avoid UI freezes.
        # sync_mode=True is used in tests to keep writes synchronous.
        self._last_save_ok = True
        self._writing_stopped = False
        # True once an order was completed whose save did not land (share down).
        # The next order cannot start until the writer has caught up.
        self._completion_unsaved = False
        # Answers "is this PC still the list's owner?"; see set_write_guard().
        self._write_guard = None
        self._owner_seen_at = 0.0  # monotonic time the guard last said "yours"
        self._state_writer = AsyncStateWriter(
            self._do_atomic_write, retry_seconds=SAVE_RETRY_SECONDS
        )

        logger.info(f"PackerLogic initialized for client {client_id}")
        logger.debug(f"Work directory: {self.work_dir}")
        logger.debug(f"Barcode directory: {self.barcode_dir}")
        logger.debug(f"Reports directory: {self.reports_dir}")
        logger.debug(f"Loaded {len(self.sku_map)} SKU mappings")
        logger.debug("Phase 2b timing variables initialized (loaded from state if available)")

    def _load_sku_mapping(self) -> dict[str, str]:
        """
        Load SKU mapping from ProfileManager for the current client.

        SKU mappings allow barcodes from products to be translated to internal SKU codes.
        This is useful when:
        - Products have multiple barcode standards (EAN-13, UPC, manufacturer codes)
        - Supplier barcodes differ from internal SKU system
        - Same product has different barcodes from different suppliers

        For small warehouses, this is critical because products often come from
        multiple suppliers with different barcode systems, but need to be tracked
        under a single internal SKU.

        The method normalizes all barcode keys (lowercase, alphanumeric only) to ensure
        consistent matching regardless of scanner input variations.

        Returns:
            Dictionary of normalized barcode -> SKU mappings
            Example: {"7290018664100": "SKU-CREAM-01", "8809765431234": "SKU-SERUM-02"}
            Returns empty dict if loading fails (graceful degradation)
        """
        try:
            # Load raw mappings from centralized storage (file server)
            mappings = self.profile_manager.load_sku_mapping(self.client_id)

            # Normalize all barcode keys for consistent matching
            # This handles variations in scanner output (spaces, dashes, mixed case)
            # Original SKU values are preserved as-is
            normalized = {self._normalize_sku(k): v for k, v in mappings.items()}

            logger.debug(f"Loaded {len(normalized)} SKU mappings for client {self.client_id}")
            return normalized
        except Exception:
            # Graceful degradation: if SKU mapping fails to load, continue without it
            # Scanned barcodes will be matched directly against order SKUs
            logger.exception("Error loading SKU mappings")
            return {}

    def set_sku_map(self, sku_map: dict[str, str]):
        """Use `sku_map` (barcode -> SKU, as saved) for matching from now on.

        In memory only: whoever changed the mapping has already saved it, and
        saving it again here replaced the whole table a second time (AUDIT-02-3).
        """
        logger.info(f"Updating SKU mapping: {len(sku_map)} entries")
        self.sku_map = {self._normalize_sku(k): v for k, v in sku_map.items()}

    def _get_state_file_path(self) -> str:
        """
        Return path to packing_state.json in work_dir root.

        For unified workflow: work_dir/packing_state.json
        For Excel workflow: barcodes/packing_state.json (backward compatible)
        """
        return str(self.work_dir / STATE_FILE_NAME)

    def _get_summary_file_path(self) -> str:
        """
        Return path to session_summary.json in work_dir root.

        For unified workflow: work_dir/session_summary.json
        For Excel workflow: barcodes/session_summary.json (backward compatible)
        """
        return str(self.work_dir / SUMMARY_FILE_NAME)

    def _read_state_file(self, state_file: str) -> dict:
        """Read packing_state.json straight from disk, retrying transient errors.

        Not through JSONCache: its get() returns the default on any error,
        which is exactly what hid a network hiccup as "no saved progress".
        """
        last_error = None
        for attempt in range(STATE_READ_ATTEMPTS):
            try:
                with open(state_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError) as exc:  # JSONDecodeError is a ValueError
                last_error = exc
                if attempt < STATE_READ_ATTEMPTS - 1:
                    time.sleep(STATE_READ_RETRY_SECONDS)
                continue
            if not isinstance(data, dict):
                raise PackingStateUnreadableError(
                    f"{state_file}: root is {type(data).__name__}, not an object"
                )
            return data
        raise PackingStateUnreadableError(f"{state_file}: {last_error}")

    def _load_session_state(self):
        """
        Load the packing state for the session from JSON file with caching.

        This method supports both old and new state file formats for backward compatibility:
        - Old format: {'in_progress': {...}, 'completed_orders': [...]}
        - New format: Full state with metadata (session_id, timestamps, progress, etc.)

        Raises PackingStateUnreadableError if the file exists but cannot be read: a
        session must never open empty over saved progress.
        """
        state_file = self._get_state_file_path()

        if not os.path.exists(state_file):
            logger.debug("No existing session state found, starting fresh")
            self.session_packing_state = {'in_progress': {}, 'completed_orders': [], 'skipped_orders': [], 'skipped_orders_timing': {}, 'skipped_orders_reasons': {}}
            return

        data = self._read_state_file(state_file)
        # Legacy format wrapped the state in {"data": {...}}
        state_data = data["data"] if isinstance(data.get("data"), dict) else data

        try:
            # Load core packing state with validation
            # CRITICAL FIX: Validate in_progress structure to prevent AttributeError on resume
            raw_in_progress = state_data.get('in_progress', {})
            validated_in_progress = {}

            if isinstance(raw_in_progress, dict):
                for order_num, order_state in raw_in_progress.items():
                    # Skip internal metadata keys (like _timing)
                    if order_num.startswith('_'):
                        continue

                    # Validate that order_state is a list
                    if not isinstance(order_state, list):
                        logger.error(
                            f"CRITICAL: Invalid order state for {order_num}: expected list, got {type(order_state).__name__}. "
                            f"Skipping this order to prevent crash."
                        )
                        continue

                    # Validate that each item in the list is a dict
                    validated_items = []
                    for idx, item_state in enumerate(order_state):
                        if not isinstance(item_state, dict):
                            logger.error(
                                f"CRITICAL: Invalid item state in order {order_num} at index {idx}: "
                                f"expected dict, got {type(item_state).__name__}. Skipping this item."
                            )
                            continue

                        # Ensure critical keys exist (be lenient for backward compatibility)
                        # Support multiple legacy formats for SKU identification:
                        # - New format: 'original_sku' and/or 'normalized_sku'
                        # - Legacy format: 'sku' (used by old tests and early versions)

                        # Check if item has any form of SKU identifier
                        has_sku = 'original_sku' in item_state or 'normalized_sku' in item_state or 'sku' in item_state

                        if has_sku:
                            # Migrate legacy 'sku' field to new format if needed
                            if 'sku' in item_state and 'original_sku' not in item_state:
                                item_state['original_sku'] = item_state['sku']
                                logger.debug(f"Migrated legacy 'sku' field to 'original_sku' in {order_num}")

                            if 'original_sku' in item_state and 'normalized_sku' not in item_state:
                                # Generate normalized_sku from original_sku if missing
                                item_state['normalized_sku'] = self._normalize_sku(item_state['original_sku'])
                                logger.debug(f"Generated normalized_sku from original_sku in {order_num}")
                            elif 'normalized_sku' in item_state and 'original_sku' not in item_state:
                                # Use normalized_sku as original_sku if original is missing
                                item_state['original_sku'] = item_state['normalized_sku']
                                logger.debug(f"Used normalized_sku as original_sku in {order_num}")

                            # Fill in missing optional fields with defaults
                            if 'packed' not in item_state:
                                item_state['packed'] = 0
                                logger.debug(f"Added default packed=0 for item in {order_num}")
                            if 'required' not in item_state:
                                item_state['required'] = 0
                                logger.debug(f"Added default required=0 for item in {order_num}")
                            if 'row' not in item_state:
                                item_state['row'] = idx
                                logger.debug(f"Added default row={idx} for item in {order_num}")

                            validated_items.append(item_state)
                        else:
                            logger.error(
                                f"CRITICAL: Item state in order {order_num} at index {idx} has no SKU identifier "
                                f"(missing 'original_sku', 'normalized_sku', and 'sku'). Skipping item."
                            )

                    # Only include orders with valid items
                    if validated_items:
                        validated_in_progress[order_num] = validated_items
                    else:
                        logger.warning(f"Order {order_num} has no valid items after validation, skipping")
            else:
                logger.error(f"in_progress is not a dict: {type(raw_in_progress).__name__}, using empty state")

            self.session_packing_state['in_progress'] = validated_in_progress
            logger.debug(f"Loaded and validated {len(validated_in_progress)} in-progress orders")

            # Handle both new format (completed: list of dicts) and old format (completed_orders: list of strings)
            if 'completed' in state_data:
                # New format: list of dicts with metadata
                completed_list = state_data.get('completed', [])
                if completed_list and isinstance(completed_list[0], dict):
                    # Extract order numbers from metadata dicts
                    self.session_packing_state['completed_orders'] = [
                        item['order_number'] for item in completed_list if 'order_number' in item
                    ]

                    # CRITICAL: Restore timing metadata for Phase 2b
                    self.completed_orders_metadata = []
                    for item in completed_list:
                        metadata = {
                            'order_number': item['order_number'],
                            'started_at': item.get('started_at'),
                            'completed_at': item.get('completed_at'),
                            'duration_seconds': item.get('duration_seconds', 0),
                            'items_count': item.get('items_count', 0),
                            'items': item.get('items', []),
                            # Restore 1.7 quality counters so generate_session_summary()
                            # aggregates correctly across resumed sessions.
                            'corrections': item.get('corrections', 0),
                            'extra_scans_count': item.get('extra_scans_count', 0),
                            'unknown_scans_count': item.get('unknown_scans_count', 0),
                            'time_to_first_scan_seconds': item.get('time_to_first_scan_seconds'),
                            'worker_id': item.get('worker_id'),
                            'worker_name': item.get('worker_name'),
                        }
                        if item.get('lines'):
                            metadata['lines'] = item['lines']
                        if item.get('kept_extras'):
                            metadata['kept_extras'] = item['kept_extras']
                        self.completed_orders_metadata.append(metadata)

                    logger.info(f"Restored {len(self.completed_orders_metadata)} orders with timing metadata")
                else:
                    # Fallback if completed is just a list of strings
                    self.session_packing_state['completed_orders'] = completed_list
                    self.completed_orders_metadata = []
                    logger.debug("Loaded old format state (no timing metadata)")
            else:
                # Old format: simple list of order numbers
                self.session_packing_state['completed_orders'] = state_data.get('completed_orders', [])
                self.completed_orders_metadata = []
                logger.debug("Old format: no timing metadata available")

            # Load skipped orders list (added in later versions; default to empty list)
            self.session_packing_state['skipped_orders'] = state_data.get('skipped_orders', [])
            self.session_packing_state['completed_off_list'] = list(state_data.get('completed_off_list', []))
            self.stats_recorded_orders = list(state_data.get('stats_recorded_orders', []))
            self.session_packing_state['reopened'] = dict(state_data.get('reopened', {}))
            self.session_packing_state['take_out'] = dict(state_data.get('take_out', {}))
            # Load skipped orders timing (maps order_num -> ISO skip timestamp)
            self.session_packing_state['skipped_orders_timing'] = state_data.get('skipped_orders_timing', {})
            # Reasons for skips (absent in sessions written before reasons existed: legacy skips)
            self.session_packing_state['skipped_orders_reasons'] = state_data.get('skipped_orders_reasons', {})

            # Load metadata if present (new format)
            if 'session_id' in state_data:
                self.session_id = state_data.get('session_id')
                self.packing_list_name = state_data.get('packing_list_name')
                self.started_at = state_data.get('started_at')
                self.idle_seconds = state_data.get('idle_seconds', 0)
                if state_data.get('status') == 'completed' and state_data.get('last_updated'):
                    from shared.metadata_utils import (
                        calculate_duration,
                        get_current_timestamp,
                    )
                    self.idle_seconds += calculate_duration(
                        state_data['last_updated'], get_current_timestamp()
                    )
                # worker_pc is set from environment in __init__, but can be overridden from state
                logger.debug(f"Loaded session metadata: {self.session_id}")

            # Each open order's timing, scan records and extras wait until it is opened again.
            raw = raw_in_progress if isinstance(raw_in_progress, dict) else {}
            by_order = raw.get('_timing_by_order')
            if isinstance(by_order, dict):
                self._parked_timing = {
                    order: timing for order, timing in by_order.items()
                    if order in validated_in_progress and isinstance(timing, dict)
                }
            elif isinstance(raw.get('_timing'), dict):
                # Before AUDIT-01-1 one unnamed block was saved: it belongs to the order that was open.
                owner = (state_data.get('progress') or {}).get('in_progress_order')
                if owner in validated_in_progress:
                    self._parked_timing[owner] = {
                        **raw['_timing'], 'extras': state_data.get('_current_extras', {})
                    }

            in_progress_count = len(self.session_packing_state['in_progress'])
            completed_count = len(self.session_packing_state['completed_orders'])

            logger.info(f"Session state loaded: {in_progress_count} in progress, {completed_count} completed")

        except (OSError, json.JSONDecodeError):
            logger.exception("Error loading session state, starting fresh")
            self.session_packing_state = {'in_progress': {}, 'completed_orders': [], 'skipped_orders': [], 'skipped_orders_timing': {}, 'skipped_orders_reasons': {}}

    def _timing_snapshot(self) -> dict[str, Any]:
        """The open order's timing, scan records and extras, detached from the live objects."""
        return copy.deepcopy({
            "current_order_start_time": self.current_order_start_time,
            "items_scanned": self.current_order_items_scanned,
            "corrections": self.current_order_corrections,
            "extra_scan_count": self.current_order_extra_scan_count,
            "unknown_scan_count": self.current_order_unknown_scan_count,
            "extras": self.current_extra_items,
            "kept_extras": self.current_order_kept_extras,
        })

    def _apply_timing(self, timing: dict[str, Any] | None) -> None:
        """Make `timing` (a _timing_snapshot(), or None for a fresh order) the open order's."""
        timing = timing or {}
        self.current_order_start_time = timing.get("current_order_start_time")
        self.current_order_items_scanned = list(timing.get("items_scanned", []))
        self.current_order_corrections = timing.get("corrections", 0)
        self.current_order_extra_scan_count = timing.get("extra_scan_count", 0)
        self.current_order_unknown_scan_count = timing.get("unknown_scan_count", 0)
        self.current_extra_items = dict(timing.get("extras", {}))
        self.current_order_kept_extras = dict(timing.get("kept_extras", {}))

    def _build_state_dict(self) -> dict[str, Any]:
        """
        Build the complete state dictionary from current in-memory data.

        Must be called on the main thread (reads self.processed_df and
        self.session_packing_state which are mutated by packing logic).
        Returns a plain serialisable dict — safe to hand off to a background thread.
        """
        total_orders = len(self.orders_data) if self.orders_data else 0
        completed_orders_count = len(self.session_packing_state.get('completed_orders', []))

        total_items = self._total_items
        packed_items = sum(o.get('items_count', 0) for o in self._on_list_metadata())

        for order_state in self.session_packing_state.get('in_progress', {}).values():
            if isinstance(order_state, list):
                for item in order_state:
                    if isinstance(item, dict):
                        packed_items += item.get('packed', 0)

        from shared.metadata_utils import get_current_timestamp

        timing_by_order = dict(self._parked_timing)
        current_is_open = self.current_order_number in self.session_packing_state.get('in_progress', {})
        if current_is_open and self.current_order_start_time:
            timing_by_order[self.current_order_number] = self._timing_snapshot()

        # A deep copy: the writer thread serialises this while scans go on (AUDIT-02-12).
        return copy.deepcopy({
            "version": "1.3.0",
            "session_id": self.session_id,
            "client_id": self.client_id,
            "packing_list_name": self.packing_list_name,
            "started_at": self.started_at,
            "idle_seconds": self.idle_seconds,
            "last_updated": get_current_timestamp(),
            "status": "completed" if self.all_orders_packed() else "in_progress",
            "pc_name": self.worker_pc,
            "progress": {
                "total_orders": total_orders,
                "completed_orders": completed_orders_count,
                "in_progress_order": self.current_order_number,
                "total_items": total_items,
                "packed_items": packed_items
            },
            "in_progress": {
                **self.session_packing_state.get('in_progress', {}),
                **({"_timing_by_order": timing_by_order} if timing_by_order else {}),
                # Read by app versions from before _timing_by_order.
                **({
                    "_timing": {
                        "current_order_start_time": self.current_order_start_time,
                        "items_scanned": self.current_order_items_scanned,
                        "corrections": self.current_order_corrections,
                        "extra_scan_count": self.current_order_extra_scan_count,
                        "unknown_scan_count": self.current_order_unknown_scan_count,
                        "kept_extras": self.current_order_kept_extras,
                    }
                } if current_is_open and self.current_order_start_time else {})
            },
            "_current_extras": self.current_extra_items if self.current_extra_items else {},
            "completed": (
                self.completed_orders_metadata
                if hasattr(self, 'completed_orders_metadata') and self.completed_orders_metadata
                else self._build_completed_list()
            ),
            "skipped_orders": list(self.session_packing_state.get('skipped_orders', [])),
            "skipped_orders_timing": dict(self.session_packing_state.get('skipped_orders_timing', {})),
            "skipped_orders_reasons": dict(self.session_packing_state.get('skipped_orders_reasons', {})),
            "completed_off_list": list(self.session_packing_state.get('completed_off_list', [])),
            "take_out": dict(self.session_packing_state.get('take_out', {})),
            "stats_recorded_orders": list(self.stats_recorded_orders),
            # How a reopened order was packed, to put back if the list reverts.
            "reopened": dict(self.session_packing_state.get('reopened', {})),
        })

    def _do_atomic_write(self, state_data: dict[str, Any]) -> None:
        """
        Write state_data to disk using the shared atomic (temp-file + rename)
        helper, with the same retry-on-transient-SMB-error behavior as every
        other write path in the app.

        Called by AsyncStateWriter from a background thread.
        state_data must be a plain serialisable dict (no shared mutable objects).
        Raises when the write fails, so the writer keeps the state and retries.
        """
        if self._writing_stopped:
            logger.warning("State write dropped: this PC no longer holds the session lock")
            return

        # The share may have been away long enough for another PC to take the
        # list over. Look before writing after a failure or a quiet spell: the
        # heartbeat that notices a lost lock runs far less often than this.
        if self._write_guard is not None and (
            not self._last_save_ok
            or time.monotonic() - self._owner_seen_at > OWNER_CHECK_SECONDS
        ):
            owner = self._write_guard()
            if owner is False:
                logger.error("State write dropped: another PC has taken this list over")
                self._writing_stopped = True
                return
            if owner is None:
                self._set_save_ok(False)
                raise OSError("The session lock cannot be read; not writing yet")
            self._owner_seen_at = time.monotonic()

        state_file = self._get_state_file_path()
        total_orders = state_data.get("progress", {}).get("total_orders", 0)
        completed_orders_count = state_data.get("progress", {}).get("completed_orders", 0)
        packed_items = state_data.get("progress", {}).get("packed_items", 0)
        total_items = state_data.get("progress", {}).get("total_items", 0)

        try:
            atomic_write_json(state_file, state_data)
        except Exception:
            logger.exception("CRITICAL: Failed to save session state")
            self._set_save_ok(False)
            raise
        self._set_save_ok(True)
        logger.debug(f"Session state saved: {completed_orders_count}/{total_orders} orders, {packed_items}/{total_items} items")

    def set_write_guard(self, guard) -> None:
        """guard() -> True: still ours; False: taken over; None: cannot tell.

        Asked before a write that follows a failed one or a quiet spell.
        Set it while this PC holds the lock.
        """
        self._write_guard = guard
        self._owner_seen_at = time.monotonic()

    @property
    def writing_stopped(self) -> bool:
        """True once another PC owns the list: nothing here is written any more."""
        return self._writing_stopped

    def schedule_save(self) -> None:
        """Hand the current state to the writer without waiting for it."""
        self._save_session_state_async()

    def has_unsaved(self) -> bool:
        """True while some state has not reached disk."""
        return self._state_writer.has_unsaved()

    def wait_saved(self) -> bool:
        """Wait for the write in flight. Blocks: keep it off the UI thread."""
        return self._state_writer.flush()

    def discard_unsaved(self) -> None:
        """Give up on state that did not land: no further tries."""
        self._state_writer.drop_all()

    def stop_writing(self) -> None:
        """Drop every state write from now on, pending ones included.

        For a PC that lost its session lock: the new owner's packing state
        is the live one, and ours must not overwrite it (spec B3).
        """
        self._writing_stopped = True
        self._state_writer.drop_all()  # also ends the retries

    def _set_save_ok(self, ok: bool) -> None:
        """Emit save_failed on a change only. Runs on the writer thread; Qt
        queues the signal to the receiver's (UI) thread."""
        if ok != self._last_save_ok:
            self._last_save_ok = ok
            self.save_failed.emit(not ok)

    def _save_session_state_async(self) -> None:
        """
        Schedule an async write of the current state (non-blocking).

        Use on the hot path (every SKU scan, cancel, extra) where a small
        write delay is acceptable and UI responsiveness matters most.
        """
        self._state_writer.schedule(self._build_state_dict())

    def _save_session_state_sync(self) -> bool:
        """
        Flush any pending async write, write the current state, and wait for one
        attempt to finish.

        Use at order-complete and session-end checkpoints. Returns True when the
        state is on disk. False means the share refused it: the writer keeps
        retrying every SAVE_RETRY_SECONDS and the save_failed banner is up.
        """
        with timed("order save"):
            self._state_writer.flush()
            self._state_writer.schedule(self._build_state_dict())
            return self._state_writer.flush()

    def _checkpoint_order_complete(self) -> bool:
        """Save right after an order completed; remember if it did not land."""
        landed = self._save_session_state_sync()
        if not landed:
            self._completion_unsaved = True
            logger.warning("Completed order is not saved yet; the next order waits")
        return landed

    @property
    def completion_unsaved(self) -> bool:
        """True while a completed order has not reached disk yet."""
        return self._completion_unsaved and self._state_writer.has_unsaved()

    def save_state(self) -> bool:
        """Public API: flush any pending async write and save current state.

        Returns True when the state landed on disk.
        """
        return self._save_session_state_sync()

    def close(self) -> None:
        """
        Flush any pending state write and shut down the background writer thread.

        Call this when the session ends or the PackerLogic instance is discarded.
        """
        self._state_writer.shutdown()

    def _build_completed_list(self) -> list[dict[str, Any]]:
        """
        Build list of completed orders with timestamps and durations.

        Returns:
            List of dicts with order metadata:
            [
                {
                    "order_number": "ORDER-001",
                    "completed_at": "2025-11-10T14:35:12",
                    "items_count": 3,
                    "duration_seconds": 45
                }
            ]

        Note: This is a basic implementation. Full timestamps tracking requires
        storing start time for each order (future enhancement).
        """
        from shared.metadata_utils import get_current_timestamp
        # Single approximate timestamp for the whole fallback list (not per-order)
        fallback_ts = get_current_timestamp()
        completed_list = []

        for order_number in self.session_packing_state.get('completed_orders', []):
            items_count = 0
            if order_number in self.orders_data:
                items_count = len(self.orders_data[order_number].get('items', []))

            completed_list.append({
                "order_number": order_number,
                "completed_at": fallback_ts,  # Approximation — no per-order timestamps available
                "items_count": items_count,
                # duration_seconds omitted: no start time available in fallback path
            })

        return completed_list

    def _complete_current_order(self):
        """Complete current order with timing metadata

        Called when all items in order are scanned. Records completion time,
        calculates duration, and stores detailed timing data for analytics.

        Phase 2b: Enhanced timing tracking
        """
        from shared.metadata_utils import calculate_duration, get_current_timestamp

        if not self.current_order_number:
            logger.warning("_complete_current_order called but no current order")
            return

        # Record completion time
        completed_at = get_current_timestamp()

        # Calculate order duration
        if self.current_order_start_time:
            duration_seconds = calculate_duration(
                self.current_order_start_time,
                completed_at
            )
        else:
            duration_seconds = 0
            logger.warning(f"Order {self.current_order_number} has no start time")

        # Extract first-scan latency from scan records (if any)
        time_to_first_scan = None
        for record in self.current_order_items_scanned:
            if "time_to_first_scan_seconds" in record:
                time_to_first_scan = record["time_to_first_scan_seconds"]
                break

        # items_count = total units packed (sum of quantities across all scan records).
        # Using sum() rather than len() correctly accounts for force-confirm records
        # that represent multiple units in a single record entry.
        items_count = sum(r.get('quantity', 1) for r in self.current_order_items_scanned)

        # Build order metadata record with full 1.7 metrics
        order_metadata = {
            "order_number": self.current_order_number,
            "started_at": self.current_order_start_time,
            "completed_at": completed_at,
            "duration_seconds": duration_seconds,
            "items_count": items_count,
            "items": copy.deepcopy(self.current_order_items_scanned),
            # What the order held when it was packed (_reopen_if_items_added).
            "lines": [[_raw_sku(row), row['required']] for row in self.current_order_state],
            "worker_id": self.worker_id,
            "worker_name": self.worker_name,
            # 1.7 per-order counters
            "corrections": self.current_order_corrections,
            "extra_scans_count": self.current_order_extra_scan_count,
            "unknown_scans_count": self.current_order_unknown_scan_count,
        }
        if time_to_first_scan is not None:
            order_metadata["time_to_first_scan_seconds"] = time_to_first_scan
        if self.current_order_kept_extras:
            order_metadata["kept_extras"] = dict(self.current_order_kept_extras)

        # Add to completed orders metadata
        self.completed_orders_metadata.append(order_metadata)
        self.session_packing_state.get('reopened', {}).pop(self.current_order_number, None)

        logger.info(
            f"Order {self.current_order_number} completed: "
            f"duration={duration_seconds}s, items={items_count}, "
            f"corrections={self.current_order_corrections}, "
            f"extras={self.current_order_extra_scan_count}, "
            f"unknown={self.current_order_unknown_scan_count}"
        )

        # Note: We don't reset current_order_number here because it's still needed
        # for legacy state management. The reset happens in clear_current_order() or
        # when starting a new order.

    def _initialize_session_metadata(self, session_id: str | None = None, packing_list_name: str | None = None):
        """
        Initialize session metadata for state tracking.

        This should be called when starting a new packing session (loading packing list).
        Sets up timestamps and identifiers for the session.

        Args:
            session_id: Unique session identifier (e.g., "2025-11-10_1")
            packing_list_name: Name of the packing list being packed (e.g., "DHL_Orders")
        """
        if not self.started_at:
            # Only set started_at if not already set (for session restoration)
            from shared.metadata_utils import get_current_timestamp
            self.started_at = get_current_timestamp()

        if session_id:
            self.session_id = session_id
        elif not self.session_id:
            # Generate session_id from timestamp if not provided
            self.session_id = datetime.now().astimezone().strftime("%Y-%m-%d_%H-%M-%S")

        if packing_list_name:
            self.packing_list_name = packing_list_name

        logger.info(f"Session metadata initialized: {self.session_id} / {self.packing_list_name}")

    def _normalize_sku(self, sku: Any) -> str:
        """Normalize an SKU for consistent comparison. See module-level normalize_sku()."""
        return normalize_sku(sku)

    def _normalize_order_number(self, order_number: str) -> str:
        """
        Normalize order number for barcode matching.

        Identical to Shopify Tool's sanitize_order_number().
        This ensures scanned barcodes match orders regardless of special characters.

        The normalization removes special characters but preserves structural elements:
        - Keeps: alphanumeric (a-z, A-Z, 0-9), hyphen (-), underscore (_)
        - Removes: #, !, spaces, quotes, and all other special chars
        - Preserves: Case sensitivity (unlike SKU normalization)

        This allows barcodes generated by Shopify Tool to match order numbers
        stored in analysis_data.json even if the original CSV had special characters.

        Examples:
            "#1001" -> "1001"
            "ORD-123!" -> "ORD-123"
            "Test Order" -> "TestOrder"
            "ABC_123-X" -> "ABC_123-X"

        Args:
            order_number: The order number to normalize

        Returns:
            Normalized order number (alphanumeric + dash + underscore only)

        Note:
            Empty strings or None return empty string.
            Order numbers with only special chars (e.g., "###") return empty string.
        """
        if not order_number:
            return ""

        # Same normalization as Shopify Tool's sanitize_order_number()
        normalized = ''.join(c for c in str(order_number) if c.isalnum() or c in ['-', '_'])

        # Log warning if order number becomes empty after normalization
        if not normalized:
            logger.warning(f"Order number '{order_number}' has no valid alphanumeric characters")

        return normalized

    def _build_order_lookup(self):
        lookup: dict[str, str] = {}
        same: dict[str, list[str]] = {}
        for order_number in self.orders_data:
            normalized = self._normalize_order_number(order_number)
            lookup[normalized] = order_number
            same.setdefault(normalized, []).append(order_number)
        self._normalized_order_lookup = lookup
        # Numbers one barcode could mean ("#1001" and "1001").
        self._order_collisions = {key: names for key, names in same.items() if len(names) > 1}

    def order_collisions(self) -> list[list[str]]:
        """Groups of orders that scan as the same number."""
        return list(self._order_collisions.values())

    def end_check(self) -> dict[str, list[str]]:
        """What the packer should look at before ending the list, as order numbers.

        unpacked and skipped are disjoint. manual is Confirm or Force confirm;
        extra and unknown are orders where such a scan happened; kept, where an
        extra unit stayed in the box.
        """
        state = self.session_packing_state
        done = set(state.get('completed_orders', []))
        skipped = [o for o in state.get('skipped_orders', []) if o not in done]
        records: dict[str, tuple[list, int, int]] = {
            o['order_number']: (o.get('items') or [], o.get('extra_scans_count', 0),
                                o.get('unknown_scans_count', 0))
            for o in self._on_list_metadata()
        }
        open_orders = dict(self._parked_timing)
        if self.current_order_number in state.get('in_progress', {}):
            open_orders[self.current_order_number] = self._timing_snapshot()
        kept = {
            o['order_number'] for o in self._on_list_metadata() if o.get('kept_extras')
        }
        for number, timing in open_orders.items():
            if timing.get('kept_extras'):
                kept.add(number)
            records[number] = (timing.get('items_scanned') or [], timing.get('extra_scan_count', 0),
                               timing.get('unknown_scan_count', 0))
        return {
            "unpacked": [o for o in self.orders_data if o not in done and o not in skipped],
            "skipped": skipped,
            "manual": [
                number for number, (items, _extra, _unknown) in records.items()
                if any(item.get('confirmation_method') in ('manual', 'force_confirmed')
                       for item in items if isinstance(item, dict))
            ],
            "extra": [number for number, (_items, extra, _unknown) in records.items() if extra],
            "kept": [number for number in records if number in kept],
            "unknown": [number for number, (_items, _extra, unknown) in records.items() if unknown],
        }

    def waiting_overview(self) -> dict[str, Any]:
        """What Packer Mode shows between orders. Changes nothing.

        "left" counts the orders still to pack, skipped ones excluded, with one
        row per courier, largest first. "back" is the skipped orders, then the
        ones left half packed. "last" is the newest order still counted packed.
        """
        state = self.session_packing_state
        done = set(state.get('completed_orders', []))
        skipped = [o for o in state.get('skipped_orders', [])
                   if o in self.orders_data and o not in done]
        reasons = state.get('skipped_orders_reasons', {})
        back = [{"order": o, "started": False, "reason": reasons.get(o)} for o in skipped]
        back += [
            {"order": o, "started": True, "reason": None}
            for o, rows in state.get('in_progress', {}).items()
            if o in self.orders_data and o not in done and o not in skipped
            and any(row.get('packed', 0) > 0 for row in rows)
        ]

        couriers = [
            {"courier": str(row["courier"]), "left": row["orders"] - row["done"]}
            for row in courier_totals(self.packing_list_df, done | set(skipped))
            if row["orders"] > row["done"]
        ]
        couriers.sort(key=lambda row: -row["left"])

        last = None
        packed = self._on_list_metadata()
        # By time: a restored reopening is appended out of order.
        newest = max(packed, key=lambda o: str(o.get('completed_at') or ''), default=None)
        if newest and newest.get('order_number') in self.orders_data:
            number = newest['order_number']
            last = {
                "order": number,
                "courier": str(self.orders_data[number]['items'][0].get('Courier', '')),
                "items": newest.get('items_count', 0),
            }

        return {
            "left": sum(1 for o in self.orders_data if o not in done and o not in skipped),
            "couriers": couriers,
            "back": back,
            "last": last,
        }

    def queue_overview(self) -> dict[str, Any]:
        """The close-up view's list of orders. Changes nothing.

        "rows" is every order of the list in its own order, each "left",
        "skipped" or "packed"; packed ones newest first. "last_seconds" is how
        long the newest packed order took.
        """
        state = self.session_packing_state
        packed = [o for o in state.get('completed_orders', []) if o in self.orders_data]
        done = set(packed)
        skipped = set(state.get('skipped_orders', []))

        def row(number, kind):
            items = self.orders_data[number]['items']
            return {
                "order": str(number),
                "courier": str(items[0].get('Courier', '')) if items else "",
                "units": sum(r['required'] for r in self._fresh_order_state(items)),
                "state": kind,
            }

        rows = [
            row(o, "skipped" if o in skipped else "left")
            for o in self.orders_data if o not in done
        ]
        rows += [row(o, "packed") for o in reversed(packed)]
        newest = max(
            self._on_list_metadata(), key=lambda o: str(o.get('completed_at') or ''), default={}
        )
        return {"rows": rows, "last_seconds": newest.get('duration_seconds') or 0}

    def set_worker(self, worker_id: str | None, worker_name: str | None) -> None:
        """Orders completed from now on are theirs."""
        self.worker_id, self.worker_name = worker_id, worker_name

    def _find_order(self, scanned_text: str) -> str | None:
        """The order whose number normalizes like the scan.

        A barcode carries the number as written, so a scan with a separator
        ("#1002.1") never names an order written without it ("#10021").
        """
        order = self._normalized_order_lookup.get(self._normalize_order_number(scanned_text))
        marks = _separators(scanned_text)
        if order is None or (marks and marks != _separators(order)):
            return None
        return order

    def matched_order(self, scanned_text: str) -> str | None:
        """The order a scan names, when it names exactly one."""
        normalized = self._normalize_order_number(scanned_text)
        if normalized in self._order_collisions:
            return None
        return self._find_order(scanned_text)

    def reopen_order(self, order_number: str) -> bool:
        """Make a packed order unpacked again; its next scan starts from zero.

        stats_recorded_orders keeps it, so packing it again is not counted
        twice. False when it was not packed.
        """
        completed = self.session_packing_state['completed_orders']
        if order_number not in completed:
            return False
        completed.remove(order_number)
        self.session_packing_state.get('reopened', {}).pop(order_number, None)
        self.completed_orders_metadata = [
            o for o in self.completed_orders_metadata if o.get('order_number') != order_number
        ]
        self.save_state()  # a write that fails is retried, with the banner up
        return True

    def colliding_orders(self, scanned_text: str) -> list[str]:
        """The orders a scan could mean, when there is more than one."""
        return self._order_collisions.get(self._normalize_order_number(scanned_text), [])

    def start_order_packing(self, scanned_text: str) -> tuple[list[dict] | None, str]:
        """
        Starts or resumes packing an order based on a scanned barcode.

        It looks up the order number, validates its status (e.g., not already
        completed), and loads its packing state into memory.

        Args:
            scanned_text (str): The content from the scanned order barcode.

        Returns:
            Tuple[List[Dict] | None, str]: A tuple containing the list of items
                                           for the order and a status string
                                           ("ORDER_LOADED", "ORDER_NOT_FOUND",
                                           "ORDER_ALREADY_COMPLETED",
                                           "SAVE_PENDING", "ORDER_AMBIGUOUS").
        """
        # STEP 1: Find order using normalized comparison
        scanned_normalized = self._normalize_order_number(scanned_text)
        logger.debug(f"Scanned text: '{scanned_text}' -> Normalized: '{scanned_normalized}'")

        # Lazy-build the lookup if orders_data was set directly (e.g. in tests)
        if not self._normalized_order_lookup and self.orders_data:
            self._build_order_lookup()

        # Find matching order in orders_data via pre-built normalized lookup (O(1))
        matched_order_number = self._find_order(scanned_text)
        # Which of two colliding orders the separators fit does not matter:
        # they are refused below.
        if scanned_normalized in self._order_collisions:
            matched_order_number = self._normalized_order_lookup[scanned_normalized]
        if matched_order_number:
            logger.debug(f"Match found: '{scanned_text}' matches order '{matched_order_number}'")

        if not matched_order_number:
            logger.info(f"Order not found for scanned text: '{scanned_text}'")
            return None, "ORDER_NOT_FOUND"

        original_order_number = matched_order_number

        # Picking one would pack it against the other order's parcel.
        if scanned_normalized in self._order_collisions:
            logger.warning(f"Scan '{scanned_text}' matches several orders; refused")
            return None, "ORDER_AMBIGUOUS"

        if original_order_number in self.session_packing_state['completed_orders']:
            return None, "ORDER_ALREADY_COMPLETED"

        # The last finished order must be on disk before the next one starts:
        # a crash now would lose it from the file.
        if self._completion_unsaved:
            if self._state_writer.has_unsaved():
                logger.info("Order start refused: the last completed order is not saved yet")
                return None, "SAVE_PENDING"
            self._completion_unsaved = False

        self.current_order_number = original_order_number
        self._unskip_current_order_if_needed()
        items = self.orders_data[original_order_number]['items']

        # Capture "is this a brand-new order?" BEFORE potentially adding it to in_progress.
        is_new_order = original_order_number not in self.session_packing_state['in_progress']

        from shared.metadata_utils import get_current_timestamp
        if is_new_order:
            self.current_order_state = self._fresh_order_state(items)
            self.session_packing_state['in_progress'][original_order_number] = self.current_order_state
            self._apply_timing({"current_order_start_time": get_current_timestamp()})
            self._save_session_state_async()
            logger.info(f"Order {original_order_number} started at {self.current_order_start_time}")
        else:
            # A returning order gets back its own timing, scan records and extras,
            # parked when it was left or saved before a restart (AUDIT-01-1).
            self.current_order_state = self.session_packing_state['in_progress'][original_order_number]
            timing = self._parked_timing.pop(original_order_number, None)
            if timing and timing.get("skipped_by", self.worker_id) != self.worker_id:
                # Another worker takes over a skipped order: their time starts now.
                timing = {**timing, "current_order_start_time": get_current_timestamp()}
            self._apply_timing(timing)
            if not self.current_order_start_time:
                self.current_order_start_time = get_current_timestamp()
                logger.warning(
                    f"Order {original_order_number} resumed but had no start time; "
                    "resetting to now"
                )
            logger.info(
                f"Order {original_order_number} resumed; "
                f"preserving start_time={self.current_order_start_time}, "
                f"{len(self.current_order_items_scanned)} items already scanned"
            )

        return items, "ORDER_LOADED"

    def _fresh_order_state(self, items: list[dict]) -> list[dict]:
        """One unpacked state row per list line that has a SKU; `row` is the line's index."""
        state = []
        for i, item in enumerate(items):
            sku = item.get('SKU')
            if not sku:
                continue
            try:
                quantity = int(float(item.get('Quantity', 0)))
            except (ValueError, TypeError):
                quantity = 1
            state.append({
                'original_sku': sku,
                'normalized_sku': self._normalize_sku(sku),
                # Below zero would never equal `packed`: the order could not close.
                'required': max(quantity, 0),
                'packed': 0,
                'row': i,
            })
        return state

    def session_item_counts(self) -> tuple[int, int]:
        """(packed, on the list) items over every order, not only the open one."""
        done = set(self.session_packing_state.get('completed_orders', []))
        in_progress = self.session_packing_state.get('in_progress', {})
        packed = total = 0
        for number, order in self.orders_data.items():
            required = sum(row['required'] for row in self._fresh_order_state(order['items']))
            total += required
            if number in done:
                packed += required
            else:
                packed += sum(row.get('packed', 0) for row in in_progress.get(number, []))
        return packed, total

    def process_sku_scan(
        self, sku: str, confirmation_method: str = "scanned", row: int | None = None
    ) -> tuple[dict | None, str]:
        """Process a scanned SKU; logs a timing line when a scan is slow."""
        with timed("scan", over_ms=100):
            return self._process_sku_scan(sku, confirmation_method, row)

    def _process_sku_scan(
        self, sku: str, confirmation_method: str, row: int | None
    ) -> tuple[dict | None, str]:
        """
        Processes a scanned SKU for the currently active order.

        This is the core method called every time a warehouse worker scans a product
        barcode. It handles:
        1. SKU normalization (to handle different barcode formats)
        2. SKU mapping translation (manufacturer barcode -> internal SKU)
        3. Matching against order requirements
        4. Updating packing progress
        5. Detecting order completion
        6. Persisting state after every scan (crash recovery)

        The method implements a sophisticated matching logic that:
        - Tries to find the SKU in the current order
        - Supports multi-quantity items (scan same SKU multiple times)
        - Detects when an item is fully packed
        - Detects when entire order is complete
        - Handles error cases (wrong SKU, already packed, etc.)

        Args:
            sku (str): The raw content from the scanned product SKU barcode.
                      Can be any format (EAN-13, UPC, manufacturer code, internal SKU)

        Returns:
            Tuple[Dict | None, str]: A tuple containing:
                - Result dictionary with packing details (if successful)
                  {"row": int, "packed": int, "is_complete": bool}
                - Status string indicating what happened:
                  * "SKU_OK" - Item packed successfully, order still in progress
                  * "ORDER_COMPLETE" - Item packed and order is now complete
                  * "SKU_NOT_FOUND" - Scanned SKU is not in this order
                  * "SKU_AMBIGUOUS" - It fits two look-alike SKUs and is neither
                  * "SKU_EXTRA" - All items with this SKU are already packed
                  * "NO_ACTIVE_ORDER" - No order currently selected
                  * "ORDER_BARCODE" - Another order's barcode, not a product
            confirmation_method: "scanned", or "manual" for the row's Confirm
                button, so a click is never recorded as a scan (AUDIT-02-9).
        """
        # Safety check: ensure an order is actually loaded
        # This prevents errors if user somehow scans before loading an order
        if not self.current_order_number:
            return None, "NO_ACTIVE_ORDER"

        # === STEP 1: Normalize scanned barcode ===
        # Remove spaces, dashes, convert to lowercase
        # This handles variations in scanner configuration and barcode formats
        normalized_scan = self._normalize_sku(sku)

        # === STEP 2: SKU Mapping Translation (if configured) ===
        # This is a critical feature for small warehouses where:
        # - Products come from multiple suppliers with different barcodes
        # - Manufacturer barcodes don't match internal SKU system
        # - Same product has different barcodes from different batches
        #
        # Example scenarios:
        #   Scan: "7290018664100" (EAN-13 barcode)
        #   Map:  "7290018664100" -> "SKU-CREAM-01" (internal SKU)
        #   Use:  "SKU-CREAM-01" for matching
        #
        # Fallback behavior:
        #   If no mapping exists, use the scanned barcode directly
        #   This ensures backward compatibility with orders that use
        #   manufacturer barcodes directly in the packing list
        # Confirm sends the line's own SKU: it is not a barcode to look up.
        if confirmation_method == "manual":
            final_sku = str(sku).strip()
        else:
            final_sku = str(self.sku_map.get(normalized_scan, sku)).strip()

        # Normalize the final SKU (whether mapped or direct)
        # This ensures consistent matching even if mapping returns non-normalized value
        normalized_final_sku = self._normalize_sku(final_sku)

        # "AB-1" and "AB1" normalize alike: where the order has both, only the
        # SKU as written says which one this is.
        wanted = normalized_final_sku
        candidates = [s for s in self.current_order_state if s['normalized_sku'] == normalized_final_sku]
        written = list(dict.fromkeys(_raw_sku(s) for s in candidates))
        if len(written) > 1:
            wanted = final_sku
            if wanted not in written:
                folded = [w for w in written if w.casefold() == wanted.casefold()]
                if len(folded) != 1:
                    return None, "SKU_AMBIGUOUS"
                wanted = folded[0]
            candidates = [s for s in candidates if _raw_sku(s) == wanted]

        # === STEP 3: Find matching item in current order ===
        # Search through all items in the order for a match
        # Important: we look for the FIRST item that:
        # 1. Matches the SKU
        # 2. Is not yet fully packed (packed < required)
        #
        # This handles multi-quantity items correctly:
        # Example: Order requires 3x "SKU-CREAM-01"
        # - First scan: packed=0 -> packed=1
        # - Second scan: packed=1 -> packed=2
        # - Third scan: packed=2 -> packed=3 (complete!)
        # A hand confirm names its line: different products can share a SKU
        # such as NO_SKU, and the unit goes to the one that was pressed.
        if row is not None:
            candidates = sorted(candidates, key=lambda s: s['row'] != row)
        found_item = None
        for item_state in candidates:
            if item_state['packed'] < item_state['required']:
                found_item = item_state
                break

        # === STEP 4: Process successful match ===
        if found_item:
            # Increment packed count for this item
            found_item['packed'] += 1

            # Check if this specific item is now complete
            # (all required quantity for this SKU has been packed)
            is_complete = found_item['packed'] == found_item['required']

            # Phase 2b: Record item scan with timestamp
            from shared.metadata_utils import calculate_duration, get_current_timestamp

            scan_timestamp = get_current_timestamp()

            # Calculate time from order start
            if self.current_order_start_time:
                time_from_order_start = calculate_duration(
                    self.current_order_start_time,
                    scan_timestamp
                )
            else:
                time_from_order_start = 0
                logger.warning("Order start time not set, cannot calculate timing")

            # Get item details from orders_data
            items_list = self.orders_data[self.current_order_number]['items']
            item_idx = found_item['row']

            # Record first-scan latency (time between order start and very first item scan)
            time_to_first_scan = (
                time_from_order_start if len(self.current_order_items_scanned) == 0 else None
            )

            # Build item scan record — quantity=1: each scan packs exactly one unit.
            # "row" is stored so cancel_item_scan() can target the correct record
            # by row index rather than by SKU (which is ambiguous when multiple
            # rows share the same SKU, e.g. split-line orders).
            item_title = (
                items_list[item_idx].get('Product_Name', normalized_final_sku)
                if item_idx < len(items_list)
                else normalized_final_sku
            )
            item_scan_record = {
                "sku": normalized_final_sku,
                "title": item_title,
                "quantity": 1,
                "row": item_idx,
                "scanned_at": scan_timestamp,
                "time_from_order_start_seconds": time_from_order_start,
                "confirmation_method": confirmation_method,
            }
            if time_to_first_scan is not None:
                item_scan_record["time_to_first_scan_seconds"] = time_to_first_scan

            # Add to scanned items list
            self.current_order_items_scanned.append(item_scan_record)

            logger.debug(f"Item {normalized_final_sku} scanned at +{time_from_order_start}s from order start")

            # Update session state (in-memory)
            self.session_packing_state['in_progress'][self.current_order_number] = self.current_order_state

            # === Check if ENTIRE order is complete ===
            # An order is complete when ALL items have been packed
            # (not just the current item)
            all_items_complete = all(s['packed'] == s['required'] for s in self.current_order_state)

            if all_items_complete:
                if self.current_extra_items:
                    # Extra items detected — wait for worker to resolve them before completing
                    status = "ORDER_COMPLETE_WITH_EXTRAS"
                    self._save_session_state_sync()
                    return {
                        "row": found_item['row'],
                        "packed": found_item['packed'],
                        "is_complete": is_complete,
                    }, status
                if self._list_blocks_completion():
                    self._save_session_state_async()
                    return None, "LIST_CHANGED"

                # Order is complete!
                status = "ORDER_COMPLETE"

                # Phase 2b: Complete order with timing metadata
                self._complete_current_order()

                # Move order from "in_progress" to "completed_orders"
                del self.session_packing_state['in_progress'][self.current_order_number]

                # Add to completed list (if not already there)
                # This check prevents duplicates in case of rare edge cases
                if self.current_order_number not in self.session_packing_state['completed_orders']:
                    self.session_packing_state['completed_orders'].append(self.current_order_number)

                # Remove from skipped list if this order was previously skipped
                self._unskip_current_order_if_needed()

                # Emit session-complete signal if all orders done
                self._check_all_complete()
            else:
                # Order still in progress
                status = "SKU_OK"

                # Calculate overall progress for this order
                # (total items packed vs total items required)
                total_packed = sum(s['packed'] for s in self.current_order_state)
                total_required = sum(s['required'] for s in self.current_order_state)

                # Emit Qt signal to update UI progress display
                # This allows the UI to show "5/8 items packed" in real-time
                self.item_packed.emit(self.current_order_number, total_packed, total_required)

            # === Save state to disk ===
            # ORDER_COMPLETE: flush first (checkpoint) so the completed order is persisted
            # before the UI transitions away.
            # SKU_OK / other: async write — UI returns immediately, write happens in background.
            if status == "ORDER_COMPLETE":
                self._checkpoint_order_complete()
            else:
                self._save_session_state_async()

            # Return success with detailed information
            return {"row": found_item['row'], "packed": found_item['packed'], "is_complete": is_complete}, status

        # === STEP 5: Handle error cases ===
        # If we reach here, the scanned SKU didn't match any unpacked item

        # Check if SKU exists in order but all items are already packed
        if candidates:
            # SKU is in order, but all required quantity already packed — track as extra
            self.current_extra_items[wanted] = self.current_extra_items.get(wanted, 0) + 1
            self.current_order_extra_scan_count += 1
            self._save_session_state_async()
            return None, "SKU_EXTRA"
        elif self._find_order(sku):
            # The next order's barcode, scanned before this one is finished (AUDIT-02-11)
            return None, "ORDER_BARCODE"
        else:
            # SKU is not in this order at all
            # Example: User scanned wrong product, or product from different order
            self.unknown_scans.append(sku)
            self.current_order_unknown_scan_count += 1
            return None, "SKU_NOT_FOUND"

    def on_the_list(self, scan: str) -> bool:
        """Whether any order on this list has the item a scan names."""
        normalized = self._normalize_sku(self.sku_map.get(self._normalize_sku(scan), scan))
        return bool(normalized) and any(
            self._normalize_sku(item.get('SKU')) == normalized
            for order in self.orders_data.values()
            for item in order['items']
        )

    def matching_skus(self, scan: str) -> list[str]:
        """The open order's SKUs, as written, that a scan could mean."""
        normalized = self._normalize_sku(self.sku_map.get(self._normalize_sku(scan), scan))
        return list(dict.fromkeys(
            _raw_sku(s) for s in self.current_order_state if s['normalized_sku'] == normalized
        ))

    def clear_current_order(self):
        """Clears the currently active order from memory, parking it if it is still open."""
        if self.current_order_number in self.session_packing_state['in_progress']:
            self._parked_timing[self.current_order_number] = self._timing_snapshot()
        self.current_order_number = None
        self.current_order_state = {}
        self._apply_timing(None)
        self.unknown_scans = []

    def skip_order(self, reason: str, text: str = "") -> None:
        """Mark the current order as skipped with a reason, then check for overall session completion.

        Raises ValueError, before any change, if the reason is not valid.
        """
        cleaned = clean_reason(reason, text)
        if not self.current_order_number:
            return
        from shared.metadata_utils import get_current_timestamp
        order_num = self.current_order_number
        skipped = self.session_packing_state['skipped_orders']
        if order_num not in skipped:
            skipped.append(order_num)
        # Record the skip timestamp for metrics
        self.session_packing_state.setdefault('skipped_orders_timing', {})[order_num] = get_current_timestamp()
        self.session_packing_state.setdefault('skipped_orders_reasons', {})[order_num] = cleaned
        self.clear_current_order()
        self._parked_timing.get(order_num, {})["skipped_by"] = self.worker_id
        self._check_all_complete()
        self._save_session_state_async()

    def _unskip_current_order_if_needed(self) -> None:
        """Remove current_order_number from skipped_orders if it was previously skipped."""
        skipped = self.session_packing_state['skipped_orders']
        if self.current_order_number in skipped:
            skipped.remove(self.current_order_number)
        self.session_packing_state.get('skipped_orders_reasons', {}).pop(self.current_order_number, None)

    def cancel_item_scan(self, row: int) -> tuple[dict, str]:
        """
        Decrements the packed count for the item at the given row by 1.

        Args:
            row: Row index in current_order_state.

        Returns:
            Tuple of (result_dict, status_string).
            status_string values: "ITEM_DECREMENTED", "KEPT_TAKEN_OUT",
            "ITEM_ALREADY_ZERO", "NO_ACTIVE_ORDER"
        """
        if not self.current_order_number:
            return {}, "NO_ACTIVE_ORDER"
        item = next((s for s in self.current_order_state if s.get('row') == row), None)
        if item is None:
            return {}, "NO_ACTIVE_ORDER"
        if item['packed'] <= 0:
            return {"row": row, "packed": 0}, "ITEM_ALREADY_ZERO"
        # A kept extra is the last unit that went in, so it comes out first.
        sku = _raw_sku(item)
        if self.current_order_kept_extras.get(sku, 0) > 0:
            self.current_order_kept_extras[sku] -= 1
            if not self.current_order_kept_extras[sku]:
                del self.current_order_kept_extras[sku]
            self.current_order_corrections += 1
            self._save_session_state_async()
            return {"row": row, "packed": item['packed']}, "KEPT_TAKEN_OUT"
        item['packed'] -= 1
        self.current_order_corrections += 1

        # Adjust the most recent scan record for this item so that items_count in the
        # completed-order metadata reflects only the final packed quantity.
        # Match by row (precise) so that cancelling row N never accidentally modifies a
        # record belonging to a different row that happens to share the same SKU.
        # Records with quantity > 1 (e.g. a force-confirm record) are decremented rather
        # than deleted, since only one unit is being cancelled at a time.
        for i in range(len(self.current_order_items_scanned) - 1, -1, -1):
            rec = self.current_order_items_scanned[i]
            if rec.get('row') == row:
                if rec.get('quantity', 1) > 1:
                    rec['quantity'] -= 1
                else:
                    self.current_order_items_scanned.pop(i)
                break

        self.session_packing_state['in_progress'][self.current_order_number] = self.current_order_state
        self._save_session_state_async()
        return {"row": row, "packed": item['packed']}, "ITEM_DECREMENTED"

    def force_confirm_item(self, row: int) -> tuple[dict, str]:
        """
        Forces an item row to fully packed (packed = required).

        Args:
            row: Row index in current_order_state.

        Returns:
            Tuple of (result_dict, status_string).
            result_dict keys: "row", "packed", "is_complete", "order_complete"
            status_string values: "FORCE_CONFIRMED", "NO_ACTIVE_ORDER"
        """
        if not self.current_order_number:
            return {}, "NO_ACTIVE_ORDER"
        item = next((s for s in self.current_order_state if s.get('row') == row), None)
        if item is None:
            return {}, "NO_ACTIVE_ORDER"

        # Add a scan record for the force-confirmed quantity (remaining unpacked qty).
        # This ensures _complete_current_order() sees a full items list with timestamps.
        from shared.metadata_utils import calculate_duration, get_current_timestamp
        force_timestamp = get_current_timestamp()
        time_from_start = (
            calculate_duration(self.current_order_start_time, force_timestamp)
            if self.current_order_start_time else 0
        )
        items_list = self.orders_data[self.current_order_number]['items']
        item_idx = item.get('row', 0)
        item_title = (
            items_list[item_idx].get('Product_Name', item['normalized_sku'])
            if 0 <= item_idx < len(items_list)
            else item['normalized_sku']
        )
        # quantity = remaining units being force-confirmed (packed will jump from current to required)
        remaining_qty = item['required'] - item['packed']
        force_record = {
            "sku": item['normalized_sku'],
            "title": item_title,
            "quantity": remaining_qty,
            "row": item_idx,
            "scanned_at": force_timestamp,
            "time_from_order_start_seconds": time_from_start,
            "confirmation_method": "force_confirmed",
        }
        # Only add record if there are remaining units to force-confirm
        if remaining_qty > 0:
            self.current_order_items_scanned.append(force_record)

        item['packed'] = item['required']
        self.session_packing_state['in_progress'][self.current_order_number] = self.current_order_state
        all_done = all(s['packed'] >= s['required'] for s in self.current_order_state)
        if all_done and not self.current_extra_items and self._list_blocks_completion():
            self._save_session_state_async()
            return {}, "LIST_CHANGED"
        if all_done and not self.current_extra_items:
            self._complete_current_order()
            del self.session_packing_state['in_progress'][self.current_order_number]
            if self.current_order_number not in self.session_packing_state['completed_orders']:
                self.session_packing_state['completed_orders'].append(self.current_order_number)
            self._unskip_current_order_if_needed()
            self._check_all_complete()
            self._checkpoint_order_complete()  # Checkpoint: order now complete
        else:
            self._save_session_state_async()
        return {
            "row": row,
            "packed": item['required'],
            "is_complete": True,
            "order_complete": all_done and not self.current_extra_items,
        }, "FORCE_CONFIRMED"

    def _check_all_complete(self):
        """Emit all_orders_complete once every order is packed.

        A skipped order holds the list open: the waiting screen keeps it in
        sight with the scanner on, and the packer ends the session by hand.
        """
        total = len(self.orders_data)
        done = len(self.session_packing_state['completed_orders'])
        if total > 0 and done >= total:
            self.all_orders_complete.emit()

    def _resolve_one_extra(self, normalized_sku: str) -> tuple[dict, str]:
        """Decrement one unit of an extra SKU, dropping the key at zero.

        Returns: ({}, "ORDER_NOW_COMPLETE"), ({}, "EXTRA_CLEARED")
        or ({}, "EXTRA_PENDING")
        """
        count = self.current_extra_items.get(normalized_sku, 0)
        if count > 1:
            self.current_extra_items[normalized_sku] = count - 1
        else:
            self.current_extra_items.pop(normalized_sku, None)
        return self._maybe_complete_after_extra_resolution()

    def confirm_keep_extra(self, normalized_sku: str) -> tuple[dict, str]:
        """
        Acknowledges one unit of an extra item as intentionally included.

        One unit per click, like remove_extra_item: a SKU scanned twice takes
        two decisions, because each unit is its own decision. The unit stays in
        the box, so it is written on the order (kept_extras).
        """
        rows = [r for r in self.current_order_state if _raw_sku(r) == normalized_sku] or [
            r for r in self.current_order_state if r['normalized_sku'] == normalized_sku
        ]
        # A line taken back to short since the scan: this unit is not extra.
        full = all(r['packed'] >= r['required'] for r in rows)
        if rows and full and self.current_extra_items.get(normalized_sku, 0) > 0:
            sku = _raw_sku(rows[0])
            self.current_order_kept_extras[sku] = self.current_order_kept_extras.get(sku, 0) + 1
        return self._resolve_one_extra(normalized_sku)

    def remove_extra_item(self, normalized_sku: str) -> tuple[dict, str]:
        """One extra unit is taken back out, or was scanned twice: nothing to record."""
        return self._resolve_one_extra(normalized_sku)

    def _maybe_complete_after_extra_resolution(self) -> tuple[dict, str]:
        """
        After an extra item is kept/removed, check if all extras are resolved
        and complete the order if so.
        """
        if self.current_extra_items:
            self._save_session_state_async()
            return {}, "EXTRA_PENDING"
        # Extras cleared — verify all required items are actually packed
        all_items_done = all(
            s['packed'] >= s['required'] for s in self.current_order_state
        )
        if not all_items_done:
            self._save_session_state_async()
            return {}, "EXTRA_CLEARED"
        if self._list_blocks_completion():
            self._save_session_state_async()
            return {}, "LIST_CHANGED"
        # All items packed AND all extras resolved — finalize the order
        self._complete_current_order()
        del self.session_packing_state['in_progress'][self.current_order_number]
        if self.current_order_number not in self.session_packing_state['completed_orders']:
            self.session_packing_state['completed_orders'].append(self.current_order_number)
        self._unskip_current_order_if_needed()
        self._check_all_complete()
        self._checkpoint_order_complete()  # Checkpoint: order now complete
        return {}, "ORDER_NOW_COMPLETE"

    def _parse_list(self, packing_data: dict, list_name: str):
        """(DataFrame, orders_data, total items) of a list's JSON, or None when it is empty."""
        # Extract orders list
        orders_list = packing_data.get('orders', [])
        if not orders_list:
            logger.warning(f"No orders found in packing list: {list_name}")
            return None

        # Build raw order lookup for metadata preservation
        order_raw_data = {order.get('order_number', ''): order for order in orders_list}

        # Convert to DataFrame (packing list format)
        # Each order may have multiple items, need to flatten
        rows = []

        for order in orders_list:
            # Validate required order fields
            missing_fields = []
            if 'order_number' not in order:
                missing_fields.append('order_number')
            if 'courier' not in order or not order['courier']:
                missing_fields.append('courier')

            if missing_fields:
                error_msg = f"Missing required fields in order data: {missing_fields}"
                logger.error(error_msg)
                raise PackingListInvalidError(
                    error_msg, missing_fields, sorted(order), "field"
                )

            order_number = order['order_number']
            courier = order['courier']
            items = order.get('items', [])

            if not items:
                logger.warning(f"Order {order_number} has no items, skipping")
                continue

            for item in items:
                row = {
                    'Order_Number': order_number,
                    'SKU': item.get('sku', ''),
                    'Product_Name': item.get('product_name', ''),
                    'Quantity': str(item.get('quantity', 1)),  # Convert to string for consistency
                    'Courier': courier
                }

                # Add any extra fields from order
                # (e.g., customer name, address, tracking number, etc.)
                for key, value in order.items():
                    if key not in ['order_number', 'courier', 'items']:
                        # Capitalize key to match packing list style
                        formatted_key = key.replace('_', ' ').title().replace(' ', '_')
                        row[formatted_key] = str(value)

                rows.append(row)

        # Create DataFrame
        df = pd.DataFrame(rows)

        if df.empty:
            logger.warning("No order items to process")
            return None

        # Validate required columns
        missing_cols = [col for col in REQUIRED_COLUMNS if col not in df.columns]
        if missing_cols:
            error_msg = f"Missing required columns in packing list: {missing_cols}"
            logger.error(error_msg)
            raise PackingListInvalidError(
                error_msg, missing_cols, list(df.columns), "column"
            )

        try:
            total_items = int(pd.to_numeric(df['Quantity'], errors='coerce').sum())
        except Exception as e:
            logger.warning(f"Could not compute total items from Quantity column: {e}")
            total_items = 0

        logger.info(f"Converted {len(df)} items from {len(orders_list)} orders to DataFrame")

        # Group items by order and populate orders_data
        orders_data = {}
        for order_number in df['Order_Number'].unique():
            order_df = df[df['Order_Number'] == order_number]
            raw = order_raw_data.get(order_number, {})
            orders_data[order_number] = {
                'items': order_df.to_dict('records'),
                'metadata': {
                    'order_type':               raw.get('order_type') or '',
                    'shipping_provider':        raw.get('shipping_provider') or raw.get('courier') or '',
                    'destination_country':      raw.get('destination_country') or raw.get('shipping_country') or '',
                    'tags':                     list(raw.get('tags') or []),
                    'notes':                    raw.get('notes') or '',
                    'system_note':              raw.get('system_note') or '',
                    'internal_tags':            list(raw.get('internal_tags') or []),
                    'order_min_box':            raw.get('order_min_box') or '',
                    'order_fulfillment_status': raw.get('order_fulfillment_status') or '',
                },
            }

        return df, orders_data, total_items

    def _apply_list(self, df, orders_data: dict, total_items: int) -> None:
        self.packing_list_df = df
        self.processed_df = df.copy()
        self._total_items = total_items
        self.orders_data = orders_data
        self._build_order_lookup()

    def _read_list_if_changed(self) -> tuple[str, dict | None, tuple | None]:
        """(status, JSON, stamp) of the list file, waiting LIST_CHECK_SECONDS at most.

        status: "same", "read", "withdrawn", "invalid" or "unverified".
        """
        path, known = self._list_path, self._list_stamp
        late, self._list_found = self._list_found, []
        if late and late[0][0] == "read" and late[0][2] != known:
            return late[0]
        found: list[tuple] = []

        def read():
            try:
                stat = os.stat(path)
                stamp = (stat.st_mtime_ns, stat.st_size)
                if stamp == known:
                    found.append(("same", None, stamp))
                    return
                with open(path, encoding='utf-8') as f:
                    found.append(("read", json.load(f), stamp))
            except FileNotFoundError:
                # Without its folder it is the server that is gone, not the list.
                found.append(("withdrawn" if path.parent.is_dir() else "unverified", None, None))
            except OSError:
                logger.exception("Could not check the packing list")
                found.append(("unverified", None, None))
            except ValueError:
                logger.exception("The packing list is no longer readable")
                found.append(("invalid", None, None))

        # A read still stuck on the share is not joined by a second one.
        if self._list_reader is None or not self._list_reader.is_alive():
            self._list_reader = threading.Thread(target=read, name="list-check", daemon=True)
            self._list_reader.start()
            self._list_reader.join(LIST_CHECK_SECONDS)
            if not found:
                self._list_found = found  # the reader still fills it
        return found[0] if found else ("unverified", None, None)

    def refresh_list(self) -> ListCheck:
        """Take in the packing list if Fulfilment exported it again while it is open.

        The result is also left in list_check, for the window to report, when
        there is something to say.
        """
        if self._list_path is None:
            return ListCheck("same")
        status, data, stamp = self._read_list_if_changed()
        if status == "read":
            try:
                parsed = self._parse_list(data, self._list_path.stem)
                status = "read" if parsed else "withdrawn"
            except Exception:
                logger.exception("The new packing list is not valid")
                status = "invalid"
        if status == "same":
            return ListCheck("same")
        if status != "read":
            self.list_check = ListCheck(status)
            return self.list_check

        self._list_stamp = stamp
        old, new = _list_contents(self.orders_data), _list_contents(parsed[1])
        if old == new:
            return ListCheck("same")

        number = self.current_order_number
        unknown_scans = self.unknown_scans
        before = copy.deepcopy(self.current_order_state) if number else []
        if number:
            self.clear_current_order()
        self._apply_list(*parsed)
        self._reconcile_with_list()

        check = ListCheck("changed")
        if number:
            after = self.session_packing_state['in_progress'].get(number)
            if after is None:
                check.order_dropped = number not in self.orders_data
                check.order_closed = not check.order_dropped
            else:
                self.current_order_number = number
                self.current_order_state = after
                self.unknown_scans = unknown_scans
                self._apply_timing(self._parked_timing.pop(number, None))
                check.order_changed = _order_shape(before) != _order_shape(after)
                if check.order_changed:
                    self._follow_lines(after)
        check.packed_changed = [
            o for o in self.session_packing_state['completed_orders']
            if o != number and o in new and old.get(o) != new[o]
        ]
        self._save_session_state_async()
        self.list_check = check
        return check

    def _follow_lines(self, state: list[dict]) -> None:
        """Move the open order's scan records to its new lines, dropping units no line holds."""
        room = {row['row']: row['packed'] for row in state}
        kept = []
        for record in self.current_order_items_scanned:
            for row in state:
                if row['normalized_sku'] != record.get('sku') or not room[row['row']]:
                    continue
                quantity = min(record.get('quantity', 1), room[row['row']])
                room[row['row']] -= quantity
                kept.append({**record, 'row': row['row'], 'quantity': quantity})
                break
        self.current_order_items_scanned = kept

    def _list_blocks_completion(self) -> bool:
        """Checked before an order closes: True when it must not close on what is on screen."""
        check = self.refresh_list()
        return check.status in ("withdrawn", "invalid") or (
            check.order_changed or check.order_dropped or check.order_closed
        )

    def close_packed_order(self) -> bool:
        """Close the open order when every line is packed and no scan is left to do it.

        That is an order whose unpacked lines a new export removed.
        """
        if not self.current_order_number or self.current_extra_items:
            return False
        # Nothing packed is nothing to close: a list line without a SKU asks for no scan.
        if not any(s['packed'] for s in self.current_order_state):
            return False
        if not all(s['packed'] >= s['required'] for s in self.current_order_state):
            return False
        return self._maybe_complete_after_extra_resolution()[1] == "ORDER_NOW_COMPLETE"

    def load_packing_list_json(self, packing_list_path: Path) -> tuple[int, str]:
        """
        Завантажити конкретний пакінг лист з JSON файлу.

        This method loads a specific packing list JSON file generated by Shopify Tool.
        Packing list JSONs are pre-filtered collections of orders ready for packing,
        typically organized by courier or delivery method.

        Expected JSON format:
        {
          "list_name": "DHL_Orders",
          "created_at": "2025-11-11T10:00:00",
          "courier": "DHL",  # Optional, if list is courier-specific
          "total_orders": 25,
          "orders": [
            {
              "order_number": "ORDER-001",
              "courier": "DHL",
              "items": [
                {"sku": "SKU-123", "quantity": 2, "product_name": "Product A"}
              ]
            }
          ]
        }

        Args:
            packing_list_path: Повний шлях до JSON файлу пакінг листа
                              (e.g., .../packing_lists/DHL_Orders.json)

        Returns:
            Tuple[int, str]: (кількість замовлень, назва листа)

        Raises:
            ValueError: Якщо файл не існує або невалідний JSON
            RuntimeError: If barcode generation fails
        """
        logger.info(f"Loading packing list from: {packing_list_path}")

        # Validate file exists
        packing_list_path = Path(packing_list_path)
        if not packing_list_path.exists():
            error_msg = f"Packing list file not found: {packing_list_path}"
            logger.error(error_msg)
            raise ValueError(error_msg)

        # Extract list name from filename (without .json extension)
        list_name = packing_list_path.stem

        # Stamped before the read: an export made meanwhile is read again.
        stamp = None
        # Load JSON data
        try:
            stat = os.stat(packing_list_path)
            stamp = (stat.st_mtime_ns, stat.st_size)
            with open(packing_list_path, 'r', encoding='utf-8') as f:
                packing_data = json.load(f)

            logger.debug(f"Loaded packing list: {packing_data.get('list_name', list_name)}")

        except json.JSONDecodeError as e:
            error_msg = f"Invalid JSON in packing list file: {e}"
            logger.exception(error_msg)
            raise ValueError(error_msg)
        except OSError:
            # The share, not the list: start_failure words this differently.
            logger.exception("Could not read the packing list file")
            raise
        except Exception as e:
            error_msg = f"Error reading packing list file: {e}"
            logger.exception(error_msg)
            raise ValueError(error_msg)

        parsed = self._parse_list(packing_data, list_name)
        if parsed is None:
            return 0, packing_data.get('list_name', list_name)
        self._apply_list(*parsed)
        self._list_path, self._list_stamp = packing_list_path, stamp

        self._reconcile_with_list()

        # Initialize session metadata
        # Extract session_id from path if available (e.g., .../Sessions/CLIENT_M/2025-11-10_1/...)
        session_id = None
        try:
            # Try to extract session_id from path (parent directory name)
            parent_path = packing_list_path.parent
            if parent_path.name == 'packing_lists':
                # Path is .../packing_lists/list.json, go up one more level
                session_dir = parent_path.parent
                session_id = session_dir.name
        except Exception as e:
            logger.debug(f"Could not extract session_id from path: {e}")

        self._initialize_session_metadata(
            session_id=session_id,
            packing_list_name=packing_data.get('list_name', list_name)
        )

        # Count orders (barcodes pre-generated by Shopify Tool)
        try:
            order_count = len(self.orders_data)
            logger.info(f"Successfully loaded packing list '{list_name}': {order_count} orders")

            return order_count, packing_data.get('list_name', list_name)

        except Exception as e:
            error_msg = f"Error generating barcodes from packing list: {e}"
            logger.exception(error_msg)
            raise RuntimeError(_("Error generating barcodes from packing list: {error}", error=e))

    def _on_list_metadata(self) -> list[dict]:
        """completed_orders_metadata without the orders the list dropped: what counts."""
        on_list = set(self.session_packing_state.get('completed_orders', []))
        return [o for o in self.completed_orders_metadata if o.get('order_number') in on_list]

    def packed_order_numbers(self) -> list[str]:
        """Every order this list has packed, on the current list or not: what Shopify must hear."""
        state = self.session_packing_state
        return list(state.get('completed_orders', [])) + list(state.get('completed_off_list', []))

    def all_orders_packed(self) -> bool:
        """True when the list has orders and every one of them is packed.

        Skipped orders are not packed, and an order packed and then dropped from
        the list (completed_off_list) is out of every count (AUDIT-01-3). The
        state file, End Session and the registry all mean this by "completed"
        (snapshot finding 2.1).
        """
        total = len(self.orders_data) if self.orders_data else 0
        return total > 0 and len(self.session_packing_state.get('completed_orders', [])) == total

    def _reconcile_with_list(self) -> None:
        """Follow the packing list as it is now, if Shopify rewrote it after packing started.

        AUDIT-01-3 (owner: reconcile and tell). Packed orders the list no longer
        holds move to completed_off_list, out of every count; open orders the
        list dropped are forgotten; an open order whose lines changed takes the
        new lines, keeping what was packed. list_changes says what happened.
        """
        state = self.session_packing_state
        on_list = self.orders_data
        off_list = state.setdefault('completed_off_list', [])
        restored = self._undo_untouched_reopenings()

        for order in [o for o in off_list if o in on_list]:  # back on the list
            off_list.remove(order)
            if order not in state['completed_orders']:
                state['completed_orders'].append(order)
        # completed_orders is rebuilt from the saved 'completed' list, which
        # still holds orders already off the list: only new ones count as dropped.
        dropped = [o for o in state['completed_orders'] if o not in on_list and o not in off_list]
        state['completed_orders'] = [o for o in state['completed_orders'] if o in on_list]
        off_list.extend(dropped)
        self.reopened_by_list = [
            order for order in list(state['completed_orders']) if self._reopen_if_items_added(order)
        ]
        self.restored_by_list = [o for o in restored if o not in self.reopened_by_list]
        state['skipped_orders'] = [o for o in state.get('skipped_orders', []) if o in on_list]
        state['skipped_orders_reasons'] = {
            o: r for o, r in state.get('skipped_orders_reasons', {}).items() if o in state['skipped_orders']
        }
        gone = [o for o in state['in_progress'] if o not in on_list]
        for order in gone:
            self._note_take_out(order, state['in_progress'][order], [])
            del state['in_progress'][order]
            self._parked_timing.pop(order, None)

        changed = 0
        for order, saved in state['in_progress'].items():
            fresh = self._fresh_order_state(on_list[order]['items'])
            alike = _look_alikes(fresh) | _look_alikes(saved)
            shape = [(_line_key(r, alike), r['required'], r['row']) for r in fresh]
            if shape == [(_line_key(r, alike), r.get('required'), r.get('row')) for r in saved]:
                continue
            packed = {}
            for row in saved:
                key = _line_key(row, alike)
                packed[key] = packed.get(key, 0) + row.get('packed', 0)
            for row in fresh:
                key = _line_key(row, alike)
                row['packed'] = min(row['required'], packed.get(key, 0))
                packed[key] = packed.get(key, 0) - row['packed']
            self._note_take_out(order, saved, fresh)
            saved[:] = fresh  # in place: current_order_state may be this same list
            changed += 1

        self.dropped_by_list = dropped
        self.list_changes = {
            k: v for k, v in
            {"packed_reopened": len(self.reopened_by_list), "packed_dropped": len(dropped),
             "open_dropped": len(gone), "quantities_changed": changed}.items()
            if v
        }
        if self.list_changes:
            logger.warning(f"Packing list changed since packing started: {self.list_changes}")

    def _note_take_out(self, order: str, before: list[dict], after: list[dict]) -> None:
        """Remember the packed units a new list left no line for: they are still in the box."""
        units = _units_to_take_out(before, after)
        if units:
            pending = self.session_packing_state.setdefault('take_out', {})
            total = Counter(pending.get(order, {}))
            total.update(units)
            pending[order] = dict(total)

    def take_out_to_tell(self) -> dict[str, dict[str, int]]:
        """The units to take out that are due now, each told once.

        Due: the open order, and orders no longer on the list. The others wait
        until they are opened.
        """
        pending = self.session_packing_state.get('take_out', {})
        due = [o for o in pending if o == self.current_order_number or o not in self.orders_data]
        told = {o: pending.pop(o) for o in due}
        if told:
            self._save_session_state_async()
        return told

    def _undo_untouched_reopenings(self) -> list[str]:
        """Pack again every reopened order nothing was scanned into since.

        The list is then compared afresh, so one still short is reopened again.
        """
        def scanned(records) -> Counter:
            counts: Counter = Counter()
            for record in records or []:
                counts[record.get('sku')] += record.get('quantity', 1)
            return counts

        state = self.session_packing_state
        reopened = state.setdefault('reopened', {})
        restored = []
        for order, meta in list(reopened.items()):
            timing = self._parked_timing.get(order, {})
            if (order not in state['in_progress'] or timing.get('extras')
                    or timing.get('kept_extras', {}) != meta.get('kept_extras', {})
                    or scanned(timing.get('items_scanned')) != scanned(meta.get('items'))):
                continue
            del state['in_progress'][order], reopened[order]
            self._parked_timing.pop(order, None)
            state['completed_orders'].append(order)
            self.completed_orders_metadata.append(meta)
            restored.append(order)
        return restored

    def _reopen_if_items_added(self, order: str) -> bool:
        """Unpack a packed order that now lists more than went into the box.

        What was packed stays counted, so only the added units are scanned.
        An order saved before "lines" is judged by its scan records, and left
        alone when it has none.
        """
        meta = next((m for m in reversed(self.completed_orders_metadata)
                     if m.get('order_number') == order), None)
        if meta is None:
            return False
        records = [r for r in meta.get('items') or [] if isinstance(r, dict)]
        if meta.get('lines'):
            was = [{'original_sku': sku, 'packed': n} for sku, n in meta['lines']]
        else:
            was = [{'original_sku': r.get('sku', ''), 'packed': r.get('quantity', 1)} for r in records]
        if not was:
            return False
        fresh = self._fresh_order_state(self.orders_data[order]['items'])
        # Scan records hold normalized SKUs: they cannot tell look-alikes apart.
        alike = _look_alikes(fresh) | _look_alikes(was) if meta.get('lines') else set()
        packed: dict[str, int] = {}
        for row in was:
            key = _line_key(row, alike)
            packed[key] = packed.get(key, 0) + row['packed']
        for row in fresh:
            key = _line_key(row, alike)
            row['packed'] = min(row['required'], packed.get(key, 0))
            packed[key] = packed.get(key, 0) - row['packed']
        if all(row['packed'] >= row['required'] for row in fresh):
            return False

        state = self.session_packing_state
        state['completed_orders'].remove(order)
        self.completed_orders_metadata = [
            m for m in self.completed_orders_metadata if m.get('order_number') != order
        ]
        state['in_progress'][order] = fresh
        state.setdefault('reopened', {})[order] = meta
        rows = {}
        for row in fresh:
            rows.setdefault(row['normalized_sku'], row['row'])
        self._parked_timing[order] = {
            "items_scanned": [{**r, "row": rows.get(r.get('sku'), r.get('row'))} for r in records],
            "corrections": meta.get('corrections', 0),
            "extra_scan_count": meta.get('extra_scans_count', 0),
            "unknown_scan_count": meta.get('unknown_scans_count', 0),
            "kept_extras": meta.get('kept_extras', {}),
        }
        return True

    def generate_session_summary(
        self,
        worker_id: str | None = None,
        worker_name: str | None = None,
        session_type: str = "shopify"
    ) -> dict:
        """
        Generate comprehensive session summary upon completion.

        Creates a unified v1.3.0 format session summary with:
        - Session metadata (ID, client, packing list, timestamps, worker info)
        - Counts (total orders, completed orders, items, unique SKUs)
        - Performance metrics (orders/hour, items/hour, average times)

        Args:
            worker_id: Worker who completed session (e.g., "worker_001")
            worker_name: Worker display name (e.g., "Dolphin")
            session_type: "shopify" or "excel"

        Returns:
            dict: Unified session summary (v1.3.0 format, ready for JSON serialization)

        Example structure:
        {
            "version": "1.3.0",
            "session_id": "2025-11-10_1",
            "session_type": "shopify",
            "client_id": "M",
            "packing_list_name": "DHL_Orders",
            "worker_id": "worker_001",
            "worker_name": "Dolphin",
            "pc_name": "WAREHOUSE-PC-01",
            "started_at": "2025-11-10T14:30:00+02:00",
            "completed_at": "2025-11-10T16:20:45+02:00",
            "duration_seconds": 6645,
            "total_orders": 45,
            "completed_orders": 45,
            "total_items": 156,
            "unique_skus": 42,
            "metrics": {
                "avg_time_per_order": 147.6,
                "avg_time_per_item": 42.6,
                "fastest_order_seconds": 0,
                "slowest_order_seconds": 0,
                "orders_per_hour": 24.3,
                "items_per_hour": 84.2
            },
            "orders": []
        }
        """
        from shared.metadata_utils import calculate_duration, get_current_timestamp

        logger.info("Generating session summary (v1.3.0 format)")

        # Calculate timestamps and duration
        completed_at = get_current_timestamp()
        duration_seconds = 0

        if self.started_at:
            duration_seconds = calculate_duration(self.started_at, completed_at)
            if duration_seconds == 0:
                # Fallback to old method if calculate_duration fails
                try:
                    started_dt = datetime.fromisoformat(self.started_at)
                    completed_dt = datetime.now().astimezone()
                    duration_seconds = int((completed_dt - started_dt).total_seconds())
                except (ValueError, TypeError) as e:
                    logger.warning(f"Could not parse started_at for duration calculation: {e}")
            duration_seconds = max(0, duration_seconds - self.idle_seconds)

        # Calculate order and item counts
        total_orders = len(self.orders_data) if self.orders_data else 0
        completed_orders = len(self.session_packing_state.get('completed_orders', []))

        # Calculate total items
        total_items = 0
        if self.processed_df is not None:
            try:
                import pandas as pd
                total_items = int(pd.to_numeric(self.processed_df['Quantity'], errors='coerce').sum())
            except Exception as e:
                logger.warning(f"Could not calculate total_items: {e}")

        # Count unique SKUs
        unique_skus = self._count_unique_skus()

        # Calculate metrics from completed_orders_metadata
        orders_with_timing = self._on_list_metadata()
        if not orders_with_timing:
            logger.warning("No timing metadata available, metrics will be zero")

        timing_metrics = compute_order_timing_metrics(orders_with_timing)
        avg_time_per_order = timing_metrics["avg_time_per_order"]
        avg_time_per_item = timing_metrics["avg_time_per_item"]
        fastest_order_seconds = timing_metrics["fastest_order_seconds"]
        slowest_order_seconds = timing_metrics["slowest_order_seconds"]
        avg_time_to_first_scan = timing_metrics["avg_time_to_first_scan"]
        total_corrections = timing_metrics["total_corrections"]
        avg_corrections_per_order = timing_metrics["avg_corrections_per_order"]
        total_extra_scans = timing_metrics["total_extra_scans"]
        total_unknown_scans = timing_metrics["total_unknown_scans"]

        total_items_from_metadata = sum(o.get('items_count', 0) for o in orders_with_timing)

        # --- Session-level throughput ---
        orders_per_hour = 0
        items_per_hour = 0
        if duration_seconds and duration_seconds > 0:
            hours = duration_seconds / 3600.0
            if completed_orders > 0:
                orders_per_hour = round(completed_orders / hours, 1)
            items_for_rate = total_items_from_metadata if total_items_from_metadata > 0 else total_items
            if items_for_rate > 0:
                items_per_hour = round(items_for_rate / hours, 1)

        # --- Skipped orders list for the summary ---
        skipped_timing = self.session_packing_state.get('skipped_orders_timing', {})
        skipped_reasons = self.session_packing_state.get('skipped_orders_reasons', {})
        skipped_orders_list = [
            {"order_number": num, "skipped_at": skipped_timing.get(num), "status": "skipped",
             "reason": skipped_reasons.get(num)}
            for num in self.session_packing_state.get('skipped_orders', [])
        ]

        # Who the list is filed under: whoever packed most of it, not whoever
        # pressed End. Ties, and orders from before this was recorded, go to the latter.
        workers = orders_by_worker(orders_with_timing, worker_id, worker_name)
        if workers:
            top = max(workers, key=lambda w: (w["orders"], w["worker_id"] == worker_id))
            worker_id, worker_name = top["worker_id"], top["worker_name"]

        # Build unified session summary
        summary = {
            # Metadata
            "version": "1.3.0",
            "session_id": self.session_id,
            "session_type": session_type,
            "client_id": self.client_id,
            "packing_list_name": self.packing_list_name,

            # Ownership
            "worker_id": worker_id,
            "worker_name": worker_name if worker_name else "Unknown",
            "workers": workers,
            "pc_name": self.worker_pc,

            # Timing
            "started_at": self.started_at,
            "completed_at": completed_at,
            "duration_seconds": duration_seconds,

            # Counts
            "total_orders": total_orders,
            "completed_orders": completed_orders,
            "in_progress_orders": len(self.session_packing_state.get('in_progress', {})),
            "skipped_orders_count": len(skipped_orders_list),
            "total_items": total_items,
            "unique_skus": unique_skus,

            # Metrics
            "metrics": {
                "avg_time_per_order": avg_time_per_order,
                "avg_time_per_item": avg_time_per_item,
                "fastest_order_seconds": fastest_order_seconds,
                "slowest_order_seconds": slowest_order_seconds,
                "orders_per_hour": orders_per_hour,
                "items_per_hour": items_per_hour,
                # 1.7 metrics
                "avg_time_to_first_scan": avg_time_to_first_scan,
                "total_corrections": total_corrections,
                "avg_corrections_per_order": avg_corrections_per_order,
                "total_extra_scans": total_extra_scans,
                "total_unknown_scans": total_unknown_scans,
                "total_manual_confirms": timing_metrics["total_manual_confirms"],
            },

            # Completed orders with full timing data
            "orders": orders_with_timing,

            # Skipped orders list
            "skipped_orders": skipped_orders_list,
        }

        logger.info(
            f"Session summary generated: {completed_orders}/{total_orders} orders, "
            f"{len(skipped_orders_list)} skipped, {total_items} items, "
            f"{duration_seconds}s duration, {orders_per_hour} orders/hour"
        )

        return summary

    def _count_unique_skus(self) -> int:
        """Count unique SKUs across all orders

        Returns:
            int: Number of unique SKUs in the packing list
        """
        if self.processed_df is None:
            return 0

        try:
            unique_skus = self.processed_df['SKU'].nunique()
            return int(unique_skus)
        except Exception as e:
            logger.warning(f"Could not count unique SKUs: {e}")
            return 0

    def save_session_summary(
        self,
        summary_path: str | None = None,
        worker_id: str | None = None,
        worker_name: str | None = None,
        session_type: str = "shopify"
    ) -> str:
        """
        Generate and save session summary to JSON file.

        Args:
            summary_path: Optional path to save summary. If None, saves to work_dir/session_summary.json
            worker_id: Worker who completed session (e.g., "worker_001")
            worker_name: Worker display name (e.g., "Dolphin")
            session_type: "shopify" or "excel"

        Returns:
            Path to saved summary file

        Raises:
            IOError: If summary cannot be written to disk
        """
        # Generate summary with worker info
        summary = self.generate_session_summary(
            worker_id=worker_id,
            worker_name=worker_name,
            session_type=session_type
        )

        # Determine output path
        if not summary_path:
            summary_path = self._get_summary_file_path()

        # Save to file atomically (temp file + rename), same as every other
        # write path — a failure partway through must never truncate a
        # previously-good summary in place.
        try:
            atomic_write_json(summary_path, summary)

            logger.info(f"Session summary (v1.3.0) saved to: {summary_path}")
            return summary_path

        except Exception as e:
            logger.exception("Failed to save session summary")
            raise OSError(f"Failed to save session summary: {e}")

    def end_session_cleanup(self):
        """
        Perform cleanup when ending a session.

        New behavior (redesigned state management):
        - Does NOT remove packing_state.json (kept as history)
        - State files are permanent historical records
        - session_summary.json should be created separately via save_session_summary()

        Shuts down the async state writer (flushes any pending write).
        """
        logger.info("Session cleanup called (state files preserved as history)")
        self.close()
