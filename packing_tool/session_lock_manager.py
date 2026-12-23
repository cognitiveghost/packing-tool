"""
Session Lock Manager for preventing concurrent access to sessions.

This module provides file-based locking mechanism to ensure that only one
user can work on a session at a time, with crash recovery support.
"""

import json
import logging
import os
import socket
import time
import uuid
from datetime import datetime
from pathlib import Path

from packing_tool import __version__
from shared.atomic_write import atomic_write_json
from shared.i18n import N_, _

LOCK_READ_ATTEMPTS = 3
LOCK_READ_RETRY_SECONDS = 0.2
# The takeover guard is held for milliseconds; one this old was left by a crash.
GUARD_ABANDONED_SECONDS = 60
GUARD_ATTEMPTS = 5
LOCK_UNREADABLE_MSG = N_("The session lock could not be read. Try again in a moment.")
LOCK_RACE_MSG = N_("Another PC opened this session a moment ago. Try again in a moment.")


class SessionLockManager:
    """
    Manages session locks to prevent concurrent access.

    Features:
    - File-based locking with .session.lock files
    - Heartbeat mechanism to detect crashed sessions
    - Stale lock detection and recovery
    - Detailed lock information for UI display
    """

    LOCK_FILENAME = ".session.lock"
    HEARTBEAT_INTERVAL = 60  # seconds - how often to update heartbeat
    STALE_TIMEOUT = 120  # seconds - lock is stale after 2 minutes without heartbeat

    def __init__(self, profile_manager):
        """
        Initialize SessionLockManager.

        Args:
            profile_manager: ProfileManager instance for accessing session directories
        """
        self.profile_manager = profile_manager
        self.logger = logging.getLogger(self.__class__.__name__)
        self.hostname = socket.gethostname()
        self.username = self._get_username()
        self.process_id = os.getpid()
        self.app_version = __version__

    def _get_username(self) -> str:
        """
        Get current Windows username.

        Returns:
            Username or 'Unknown' if cannot be determined
        """
        try:
            return os.getlogin()
        except Exception:
            # Fallback to environment variable
            return os.environ.get('USERNAME', 'Unknown')

    def acquire_lock(
        self,
        client_id: str,
        session_dir: Path,
        worker_id: str | None = None,
        worker_name: str | None = None
    ) -> tuple[bool, str | None, dict | None]:
        """
        Attempt to acquire a lock on the session.

        Args:
            client_id: Client identifier
            session_dir: Path to session directory
            worker_id: Worker ID (e.g., "worker_001")
            worker_name: Worker display name

        Returns:
            Tuple of (success: bool, error_message: Optional[str], lock_info: Optional[Dict])
            - (True, None, None) if lock acquired successfully
            - (False, error_message, lock_info) if session is locked by another process
              (lock_info is None when the failure is a file I/O error)

        Raises:
            IOError: If file operations fail
        """
        lock_path = session_dir / self.LOCK_FILENAME

        # Check if lock already exists
        if lock_path.exists():
            is_locked, lock_info = self.is_locked(session_dir)

            if is_locked:
                if lock_info.get("unreadable") and not self.is_lock_stale(lock_info):
                    return False, _(LOCK_UNREADABLE_MSG), None

                # Check if it's our own lock (same PC and process)
                if (lock_info.get('locked_by') == self.hostname and
                    lock_info.get('process_id') == self.process_id):
                    # It's our own lock, just update heartbeat
                    self.logger.info(
                        f"Reacquiring own lock for session {session_dir.name}",
                        extra={"client_id": client_id, "session_dir": str(session_dir)}
                    )
                    self.update_heartbeat(session_dir)
                    return True, None, None
                else:
                    # Check if lock is stale
                    if self.is_lock_stale(lock_info):
                        error_msg = self._format_stale_lock_message(lock_info)
                        self.logger.warning(
                            "Session has stale lock",
                            extra={
                                "client_id": client_id,
                                "session_dir": str(session_dir),
                                "original_lock_by": lock_info.get('locked_by'),
                                "stale_for_minutes": self._get_stale_minutes(lock_info)
                            }
                        )
                        return False, error_msg, lock_info
                    else:
                        # Active lock by another process
                        error_msg = self._format_active_lock_message(lock_info)
                        self.logger.warning(
                            "Attempt to open locked session",
                            extra={
                                "client_id": client_id,
                                "session_dir": str(session_dir),
                                "locked_by": lock_info.get('locked_by'),
                                "attempted_by": self.hostname
                            }
                        )
                        return False, error_msg, lock_info

        # Create new lock
        try:
            lock_data = {
                "locked_by": self.hostname,
                "user_name": self.username,
                "lock_time": datetime.now().astimezone().isoformat(),
                "process_id": self.process_id,
                "app_version": self.app_version,
                "heartbeat": datetime.now().astimezone().isoformat(),
                "worker_id": worker_id,
                "worker_name": worker_name
            }

            # Exclusive create: two PCs past the check above cannot both win (spec B2).
            if lock_path.exists() and not self.is_locked(session_dir)[0]:
                # Still present but invalid; a valid one fails O_EXCL below.
                self._remove_lock(lock_path, lambda info: info is None)
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(lock_data, f, indent=2)

            self.logger.info(
                "Session lock acquired successfully",
                extra={
                    "client_id": client_id,
                    "session_dir": str(session_dir),
                    "locked_by": self.hostname,
                    "user_name": self.username
                }
            )
            return True, None, None

        except FileExistsError:
            self.logger.warning("Lost the lock-creation race", extra={"session_dir": str(session_dir)})
            return False, _(LOCK_RACE_MSG), None

        except Exception as e:
            self.logger.exception(
                "Failed to acquire lock",
                extra={"client_id": client_id, "session_dir": str(session_dir)},
            )
            return False, f"Failed to create lock file: {e}", None

    def release_lock(self, session_dir: Path) -> bool:
        """
        Release the lock on a session.

        Args:
            session_dir: Path to session directory

        Returns:
            True if lock was released, False otherwise
        """
        lock_path = session_dir / self.LOCK_FILENAME

        if not lock_path.exists():
            self.logger.debug(f"No lock file to release: {lock_path}")
            return True

        try:
            # Verify it's our lock before deleting
            is_locked, lock_info = self.is_locked(session_dir)
            if is_locked:
                if (lock_info.get('locked_by') == self.hostname and
                    lock_info.get('process_id') == self.process_id):
                    # It's our lock, safe to delete
                    if self._remove_lock(lock_path, self._is_ours) is False:
                        return False
                    self.logger.info(
                        "Session lock released",
                        extra={"session_dir": str(session_dir)}
                    )
                    return True
                else:
                    # Not our lock, don't delete
                    self.logger.warning(
                        "Attempted to release lock owned by another process",
                        extra={
                            "session_dir": str(session_dir),
                            "lock_owner": lock_info.get('locked_by'),
                            "attempted_by": self.hostname
                        }
                    )
                    return False
            else:
                # Lock file exists but invalid, safe to delete
                return self._remove_lock(lock_path, lambda info: info is None) is not False

        except Exception:
            self.logger.exception(
                "Failed to release lock",
                extra={"session_dir": str(session_dir)},
            )
            return False

    def is_locked(self, session_dir: Path) -> tuple[bool, dict | None]:
        """
        Check if a session is locked.

        Args:
            session_dir: Path to session directory

        Returns:
            Tuple of (is_locked: bool, lock_info: Optional[Dict])
            - (False, None) if not locked or lock file invalid
            - (True, lock_info_dict) if locked with lock details
        """
        return self._read_lock(session_dir / self.LOCK_FILENAME)

    def _is_ours(self, info: dict | None) -> bool:
        return (
            bool(info)
            and info.get("locked_by") == self.hostname
            and info.get("process_id") == self.process_id
        )

    def _remove_lock(self, lock_path: Path, wanted) -> bool | None:
        """
        Delete the lock only if it is still the one the caller judged.

        "Check, then delete" let a second PC delete the lock a first one had
        created in between. Every removal now holds an exclusive-create guard
        file while it re-reads the lock and deletes it. A live lock is never
        moved or touched: while it exists no other PC can create one.
        `wanted` gets the lock's content, or None for an invalid file.

        True: removed. False: another lock now, or the guard is busy.
        None: there was no lock left to remove.
        """
        guard = self._guard_path(lock_path)
        if not self._take_guard(guard):
            return False
        try:
            if not lock_path.exists():
                return None
            locked, info = self._read_lock(lock_path)
            if not wanted(info if locked else None):
                self.logger.warning(f"The lock changed; left in place: {lock_path}")
                return False
            lock_path.unlink()
            return True
        finally:
            self._drop_guard(guard)

    def _guard_path(self, lock_path: Path) -> Path:
        return lock_path.with_name(f"{lock_path.name}.takeover")

    def _drop_guard(self, guard: Path) -> None:
        try:
            guard.unlink(missing_ok=True)
        except OSError:
            self.logger.warning(f"Takeover guard left behind: {guard}")

    def _guard_age(self, guard: Path) -> float:
        """Seconds since the guard was made, by the file server's own clock.

        A PC's clock can be minutes off the server's, which would make a live
        guard look abandoned; a file made now carries the server's "now".
        """
        probe = guard.with_name(f"{guard.name}.{uuid.uuid4().hex}")
        try:
            probe.touch()
            return probe.stat().st_mtime - guard.stat().st_mtime
        finally:
            probe.unlink(missing_ok=True)

    def _take_guard(self, guard: Path) -> bool:
        for _attempt in range(GUARD_ATTEMPTS):
            try:
                os.close(os.open(guard, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return True
            except OSError:
                # Held by another PC (Windows may say "access denied" while it
                # is being deleted), or abandoned by one that crashed.
                try:
                    if self._guard_age(guard) > GUARD_ABANDONED_SECONDS:
                        guard.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                time.sleep(LOCK_READ_RETRY_SECONDS)
        return False

    def _read_lock(self, lock_path: Path) -> tuple[bool, dict | None]:
        """is_locked() for one file."""
        session_dir = lock_path.parent

        if not lock_path.exists():
            return False, None

        lock_info = None
        last_error = None
        for attempt in range(LOCK_READ_ATTEMPTS):
            try:
                with open(lock_path, 'r', encoding='utf-8') as f:
                    lock_info = json.load(f)
                break
            except FileNotFoundError:
                return False, None  # released between the exists() check and the read
            except (OSError, json.JSONDecodeError) as e:
                last_error = e
                if attempt < LOCK_READ_ATTEMPTS - 1:
                    time.sleep(LOCK_READ_RETRY_SECONDS)

        if lock_info is None:
            # A lock another PC is rewriting reads as broken for a moment. An
            # unreadable lock is held, never free: treating it as free let two
            # PCs open the same list (Phase 12 Bundle 2, B1).
            self.logger.warning(
                f"Failed to read lock file: {last_error}",
                extra={"session_dir": str(session_dir)}
            )
            now = datetime.now().astimezone().isoformat()
            try:
                # A live owner rewrites the lock every 60 s, renewing the mtime; one left
                # empty by a crash mid-create ages out through the stale-lock prompt.
                heartbeat = datetime.fromtimestamp(lock_path.stat().st_mtime).astimezone().isoformat()
            except OSError:
                heartbeat = now
            return True, {
                "unreadable": True,
                "locked_by": "unknown PC",
                "user_name": "unknown",
                "lock_time": now,
                "heartbeat": heartbeat,
                "process_id": None,
                "worker_id": None,
                "worker_name": None,
            }

        # Validate lock info has required fields
        required_fields = ['locked_by', 'user_name', 'lock_time', 'heartbeat']
        if not isinstance(lock_info, dict) or not all(field in lock_info for field in required_fields):
            self.logger.warning(
                f"Invalid lock file (missing fields): {lock_path}",
                extra={"session_dir": str(session_dir)}
            )
            return False, None

        # Ensure worker fields exist (backward compatibility)
        if 'worker_id' not in lock_info:
            lock_info['worker_id'] = None
        if 'worker_name' not in lock_info:
            lock_info['worker_name'] = None

        return True, lock_info

    def owns_lock(self, session_dir: Path) -> bool | None:
        """
        Whether this process holds the session's lock.

        True: ours. False: a readable lock naming another PC -- this PC must
        stop writing. None: no readable lock right now; decide nothing. A
        share outage reads as "no lock", and must not end the session.
        """
        is_locked, info = self.is_locked(session_dir)
        if not is_locked or info.get("unreadable"):
            return None
        return info.get("locked_by") == self.hostname and info.get("process_id") == self.process_id

    def update_heartbeat(self, session_dir: Path) -> bool:
        """
        Update the heartbeat timestamp in the lock file.

        This should be called periodically (every 60 seconds) to prove
        the session is still active.

        Args:
            session_dir: Path to session directory

        Returns:
            True if heartbeat updated successfully, False otherwise
        """
        lock_path = session_dir / self.LOCK_FILENAME

        if not lock_path.exists():
            self.logger.warning(
                "Cannot update heartbeat: lock file doesn't exist",
                extra={"session_dir": str(session_dir)}
            )
            return False

        # Read, check and rewrite under the removal guard: a heartbeat coming
        # back after a stall must not overwrite a lock taken over meanwhile.
        guard = self._guard_path(lock_path)
        if not self._take_guard(guard):
            return False
        try:
            return self._write_heartbeat(session_dir, lock_path)
        finally:
            self._drop_guard(guard)

    def _write_heartbeat(self, session_dir: Path, lock_path: Path) -> bool:
        max_retries = 3
        for attempt in range(max_retries):
            try:
                with open(lock_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)

                # Verify it's our lock
                if (data.get('locked_by') != self.hostname or
                    data.get('process_id') != self.process_id):
                    self.logger.warning(
                        "Attempted to update heartbeat for lock owned by another process",
                        extra={"session_dir": str(session_dir)}
                    )
                    return False

                # Update heartbeat, rewriting atomically so a reader never sees a half-written lock
                data['heartbeat'] = datetime.now().astimezone().isoformat()
                atomic_write_json(lock_path, data, indent=2)

                self.logger.debug(
                    "Heartbeat updated",
                    extra={"session_dir": str(session_dir)}
                )
                return True

            except (OSError, json.JSONDecodeError) as e:
                # Network issue or file error - don't crash
                self.logger.warning(
                    f"Failed to update heartbeat (attempt {attempt + 1}/{max_retries}): {e}",
                    extra={"session_dir": str(session_dir)}
                )
                if attempt < max_retries - 1:
                    time.sleep(0.5)
                else:
                    return False

        return False

    def takeable_lock(self, work_dir: Path | str) -> dict | None:
        """The stale lock another process left on this session, to ask about
        before taking it over.

        A live lock, our own lock and no lock are all None: the start itself
        deals with those.
        """
        if not work_dir:
            return None
        try:
            locked, lock = self.is_locked(Path(work_dir))
        except OSError:
            return None
        if not locked or not lock:
            return None
        ours = (
            lock.get("locked_by") == self.hostname
            and lock.get("process_id") == self.process_id
        )
        if ours or not self.is_lock_stale(lock):
            return None
        return lock

    def is_lock_stale(self, lock_info: dict) -> bool:
        """
        Check if a lock is stale (no recent heartbeat).

        Args:
            lock_info: Lock information dictionary

        Returns:
            True if lock is stale, False otherwise
        """
        try:
            heartbeat_str = lock_info.get('heartbeat')
            if not heartbeat_str:
                return True

            from shared.metadata_utils import parse_timestamp
            heartbeat_time = parse_timestamp(heartbeat_str)
            if not heartbeat_time:
                return True  # Can't parse, consider stale
            now = datetime.now().astimezone()
            elapsed = (now - heartbeat_time).total_seconds()

            return elapsed > self.STALE_TIMEOUT

        except (ValueError, TypeError) as e:
            self.logger.warning(f"Failed to parse heartbeat time: {e}")
            return True  # Treat invalid heartbeat as stale

    def force_release_lock(self, session_dir: Path, expected: dict | None = None) -> bool:
        """
        Forcefully release a lock, regardless of who owns it.

        This should only be used for stale locks (crash recovery).

        Args:
            session_dir: Path to session directory
            expected: The stale lock the user was asked about. When given, the
                lock is released only if it is still that lock and still stale:
                while the question was open its owner may have come back, or
                another PC may have taken the list (AUDIT-02-1).

        Returns:
            True if lock was released, False otherwise
        """
        lock_path = session_dir / self.LOCK_FILENAME

        if not lock_path.exists():
            return True

        try:
            # Get lock info for logging
            _is_locked, lock_info = self.is_locked(session_dir)
            if expected is not None and lock_info is not None:
                same = all(
                    lock_info.get(k) == expected.get(k)
                    for k in ("locked_by", "process_id", "heartbeat")
                )
                if not (same and self.is_lock_stale(lock_info)):
                    self.logger.warning(
                        "Stale lock changed before force-release; left in place",
                        extra={"session_dir": str(session_dir)},
                    )
                    return False

            # Delete the lock file, if it is still the one judged above
            def still_the_one(info: dict | None) -> bool:
                if expected is None or info is None:
                    return True
                return all(
                    info.get(k) == expected.get(k)
                    for k in ("locked_by", "process_id", "heartbeat")
                ) and self.is_lock_stale(info)

            if not self._remove_lock(lock_path, still_the_one):
                return False

            if lock_info:
                stale_minutes = self._get_stale_minutes(lock_info)
                self.logger.warning(
                    "Stale lock force-released",
                    extra={
                        "session_dir": str(session_dir),
                        "original_lock_by": lock_info.get('locked_by'),
                        "released_by": self.hostname,
                        "stale_for_minutes": stale_minutes
                    }
                )
            else:
                self.logger.info(
                    "Invalid lock file removed",
                    extra={"session_dir": str(session_dir)}
                )

            return True

        except Exception:
            self.logger.exception(
                "Failed to force-release lock",
                extra={"session_dir": str(session_dir)},
            )
            return False

    def _get_stale_minutes(self, lock_info: dict) -> int:
        """Get how many minutes the lock has been stale."""
        try:
            heartbeat_str = lock_info.get('heartbeat')
            if not heartbeat_str:
                return 0

            from shared.metadata_utils import parse_timestamp
            heartbeat_time = parse_timestamp(heartbeat_str)
            if not heartbeat_time:
                return 0
            now = datetime.now().astimezone()
            elapsed_minutes = int((now - heartbeat_time).total_seconds() / 60)
            return elapsed_minutes

        except (ValueError, TypeError):
            return 0

    def _format_active_lock_message(self, lock_info: dict) -> str:
        """Format error message for active lock."""
        locked_by = lock_info.get('locked_by', 'Unknown PC')
        user_name = lock_info.get('user_name', 'Unknown user')

        return _(
            "Session is currently active on another PC:\n{user} on {pc}\nPlease wait or choose another session.",
            user=user_name, pc=locked_by,
        )

    def _format_stale_lock_message(self, lock_info: dict) -> str:
        """Format error message for stale lock."""
        locked_by = lock_info.get('locked_by', 'Unknown PC')
        user_name = lock_info.get('user_name', 'Unknown user')
        stale_minutes = self._get_stale_minutes(lock_info)

        return _(
            "Session has a stale lock (no heartbeat for {minutes} minutes):\n{user} on {pc}\n"
            "The application may have crashed.\nYou can force-release the lock.",
            minutes=stale_minutes, user=user_name, pc=locked_by,
        )

