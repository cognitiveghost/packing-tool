# Packing Tool — User guide

## Your day

1. Start the app and pick your name (section 2).
2. Open a list: **Start** or **Continue** (section 3).
3. Click **Start packing** (section 3).
4. Scan an order, then scan each item (section 4).
5. When the list is done, click **End session** (section 9).

## Part 1 — Daily work

### 1. What Packing Tool does

Packing Tool is where you pack the orders on a packing list. Fulfilment Tool makes the packing lists for each client. You do not make them here.

A **session** is your work on one packing list. When you end it, Packing Tool saves a report.

### 2. Start the app and choose a worker

1. Open **Packing Tool**. The window and the sidebar say **Packer Assistant**. The first screen asks **Who is packing?**
2. Click your name, or press the number beside it (**1** to **9**). The **Packing** page opens. A scanned barcode picks nobody.
3. If your name is not listed, click **+ New worker**, type your name and click **Create**. You are signed in at once.
4. To close the app from this screen, click **Quit**. Later, to change worker, click **Switch** beside your name at the bottom of the sidebar.

![The worker list with three workers and the + New worker button](img/en/workers.png)

The bottom of the sidebar shows **Server connected** when this PC can reach the server. Point at it to see the server's path. If it says **Server unreachable**, see section 13.

### 3. Open a list and start packing

With no list open, the **Packing** page shows **To pack**: the lists of every client.

![The Packing page with no list open, showing the lists of every client](img/en/packing.png)

1. Find your list:
    - **Continue**: somebody started it and did not finish. Click **Continue**. If the PC that had it stopped responding, the button says **Take over…** and the app asks first.
    - **Waiting**: nobody has packed it. Click **Start**.
    - **Being packed**: it is open on another PC. The row names the worker and the PC.
2. The list opens on the **Packing** page. You cannot scan yet.
3. Click **Start packing** at the top right. Packer Mode opens and says **Scan an order barcode**.

To see fewer lists, click **All clients** at the top and pick a client, or type in **Find a list** (Ctrl+K). The page reads the lists again every 2 minutes. Press **F5** to read them now.

The page shows lists made or worked on in the last 14 days. For an older one, click **Sessions**, choose the client at the top, and double-click the session. Then click **Start packing** on the **Packing** page.

### 4. Pack an order

![Packer Mode waiting for an order, with the banner Scan an order barcode](img/en/packer-start.png)

1. Scan the order barcode. It goes into the box **Order number or SKU** at the top. If you type the number yourself, press **Enter**.
2. The order opens. Each line shows how many units are packed and how many are needed. If the order has a note, it is shown above the lines. Read it first.
3. Scan each item. Each scan packs one unit. The banner names the product and its count. A full line says **done**.
4. When every line is done, the banner says the order is packed. Scan the next order.

A green dot in the box means **Ready to scan**. **Scanner disabled** means scanning is paused, for example while a question is open.

![An open order with two items done and two still to scan](img/en/packer-scanning.png)

While no order is open, the screen shows what is next:

- **Left to pack**: how many orders remain for each courier. Skipped orders are not counted.
- **Come back to these**: skipped orders, and orders left half packed. Click **Open order**, or scan the order.
- **Last packed**: the newest packed order. **Reopen order** asks first. Then scan the order: it starts again from zero.

### 5. Choose how the order looks

Click the view button at the top, beside **Exit packing**. It shows the name of the current view. Scanning and the keys work the same in every view.

**Close-up** is for a station where you sit at the screen. This PC remembers it, for whoever works there.

![The Close-up view: the order list on the left, the order lines in the middle, order details on the right](img/en/packer-closeup.png)

- The lines are small, so about twice as many fit.
- The order list is on the left: **Left**, **Skipped** and **Packed**. When no order is open, click an order to open it, or a packed one to reopen it. On a small screen the list is under one button.
- The order's courier, country, box, tags, time and last scans are on the right.

The other four views are read from a distance. The app remembers one for each worker.

- **Table**: one line per product, with your history beside it.
- **Bench to box**: what is still on the bench on the left, what is in the box on the right.
- **Tiles**: one tile per unit. A line with more than 12 units shows a number.
- **Big count**: the last product's count in very large type, with all lines below.

### 6. Pack without scanning, and undo

Use this only when a barcode cannot be scanned.

- **+1 by hand** on a line packs one unit. The last unit of an order takes two presses: the button changes to **Press again to finish**.
- **Undo** beside the message, or **F2** (**Undo last**), takes back the last unit.
- Click a line to get more buttons at the bottom of the screen. **Undo** takes one unit off that line. **F4** (**Confirm selected**) adds one.
- On a line with more than 5 units, the **All** button with the number left, or **Force confirm**, packs them all at once. The app asks first. Click **Force confirm** to agree, or **Cancel** to stop.

![The Force confirm question, with Cancel and Force confirm](img/en/packer-force.png)

> **Important:** Use **Force confirm** only when the units are really in the box. You cannot undo it. You can only reopen the finished order and pack it again.

### 7. Extra items and unknown barcodes

**Extra** means the item is in this order, but all its units are already packed, and you scanned it again.

1. A yellow panel, **Extra items scanned**, lists it.
2. If there is one unit too many in the box, take it out and click **Remove**. Also click **Remove** if you scanned the same unit twice. Click **Keep** only if the extra unit must go in this order: it stays in the box, and the app records it on the order. Each click clears one unit.
3. The order does not close until no extra is left.

![The Extra items panel with Keep and Remove](img/en/packer-extra.png)

**No match** means the barcode does not belong to any line of this order.

![A No match row with the Map barcode button](img/en/packer-nomatch.png)

1. Look at the product. If it is the wrong product, set it aside and carry on.
2. If it is an item of this order, click **Map barcode…** on the row.
3. A window asks **Which product is this barcode?** Click the product, then **Save as** its SKU. The scan counts at once, and every PC knows the barcode from now on.

![The window that asks which product a barcode is](img/en/packer-map.png)

If the barcode is already mapped to another SKU, the window says so and the button says **Replace with**. Replace it only if you are sure: the barcode stops counting as the other SKU on every PC. **Another SKU…** opens the SKU mapping page. **Cancel** changes nothing. The scanner is off while the window is open.

### 8. Skip an order

1. Click **Skip order** at the bottom of the screen, or press **Esc**.
2. Pick a reason. For **Other**, write what happened.
3. Click **Skip order**.

The units you already packed are kept. To finish the order later, scan it again, or click **Open order** on the waiting screen.

### 9. End the session

1. When every order is packed, the screen says **Session complete**. Click **End session**.
   If only skipped orders are left, the screen says **Only skipped orders are left** and the scanner stays on. To pack one, scan it or click **Open order**. If you cannot pack them, click **End session**.
2. To end earlier, click **Exit packing**, then **End session** at the top (Ctrl+E).
3. If something needs a look, **Check before ending the session** lists it: orders not packed or skipped, units added by hand or forced, extra or unknown scans, extra items kept in the box. Click **Back to packing** to deal with it, or **End anyway**.

A list ended before every order is packed shows as **Paused**.

![The Session complete panel with End session and Exit packing](img/en/packer-complete.png)

### 10. Leave, come back and take over

- **Exit packing** goes back to the **Packing** page. The list stays open and your work is saved. Click **Start packing** to return.
- Only one list can be open on a PC. End it before you open another.
- A session shows **Stale** when the PC that had it has not answered for two minutes. Double-click it and choose **Take over and resume**, but only when that PC has really stopped.

### 11. See the open list

At the top of the **Packing** page are the list's name and how much is left. There are two tabs:

- **Orders**: every order. Type in **Filter orders** (Ctrl+K) to find one. Click an order to see its items. Right-click it for **Open in packing**, **Reopen order**, showing only its courier, or copying its number.
- **Products**: **By courier** and **SKU summary**, with **Total qty**, **Packed qty** and **Left** for each SKU.

![The Products tab, with the couriers and the SKU summary](img/en/products.png)

### 12. Look at past sessions

1. Click **Sessions** in the sidebar and choose the client at the top.
2. Filter with **All**, **Open**, **Finished** or **Abandoned sessions**, or type in **Search sessions**.
3. The list shows the last 30 days. Click **Last 30 days** to change the dates.
4. Double-click a finished session, or select it and click **View details**. Orders with a forced confirm, an extra scan, a kept extra unit or an unknown scan are first. A kept unit shows as **Extra unit kept in the box**. Click **To check** to see only those.
5. **Export Excel** saves the details as a file.

![The Sessions page with a packed, a paused and a not started session](img/en/sessions.png)

![Session details, with the worker, the PC, the times and the orders](img/en/session-details.png)

### 13. When something goes wrong

#### The list was changed in Fulfilment Tool

A window says **The packing list was exported again** and lists what changed. Read it, do what it says with the parcels, then click **Checked**. An order it says is off the list must not be shipped.

If the window says **The packing list was withdrawn**, stop. Do not ship anything from this list, and ask the person who makes the lists.

#### Server unreachable

Lists cannot be opened or ended until the server answers.

1. Click **Retry**.
2. If it still fails, click **⋯**, then **Server connection…**, and check the path. A new path works after you restart the app.
3. If it still fails, ask the person who looks after the server.

#### Progress not saved — check the network

You can finish the open order, but the next one may not open until saving works again. Check the network. If you end the session or close the app while it shows, choose **Try again**. If that fails, choose **Stay here**. **Leave without saving** loses your last scans.

#### This list is open on another PC

Another PC took over. Click **Exit packing**. If the app says your last scans were not saved, check those parcels.

#### An order is already packed

Do not pack it again. Scan the next order. If it has to be packed again, click **Reopen order**, take the items out of the box, then scan the order and every item again.

In a finished list: end any open list, open **Sessions**, then **View details**, and click **Open to reopen an order**. Click **Start packing**, scan the order and click **Reopen order**. When it is packed, click **End session** again.

#### No order matches the number

The order is not on this list. Check the number and scan again.

#### Finish or skip the open order first

You scanned another order while one is open. Finish it, or click **Skip order**.

#### Order numbers look the same

Two orders have numbers that scan the same, so they cannot be opened. Ask for the numbers to be fixed in Fulfilment Tool.

## Part 2 — Setting up

### Workers

On the first screen, click **+ New worker**, type a name (up to 24 characters) and click **Create**. The name can use letters, numbers, spaces, dots, hyphens and apostrophes. Two workers cannot have the same name.

### SKU mapping

A mapping links a product barcode to the SKU on the packing list. It is saved on the file server, and every PC uses it.

1. Click **SKU mapping** at the bottom of the sidebar.
2. Click **Add mapping**. Scan the barcode, type the **Internal SKU**, and click **Add**.
3. To change a mapping, click **Edit** (pencil). To remove one, click **Delete** (trash).
4. Click **Save**. Nothing changes for other PCs until you save.
5. **Reload from server** drops your changes. **Cancel** leaves the page, and asks first if there are unsaved changes.

![The SKU mapping page](img/en/sku-mapping.png)

### Map a SKU while packing

For a line with no barcode yet, click the line, then **Map SKU** at the bottom of the screen. Scan the product barcode and click **Add**. It is saved at once. This does not pack the item: scan it again in the order. **Back to packing** leaves without a change.

![The SKU mapping page opened from Packer Mode, with the SKU filled in](img/en/quick-map.png)

### Language, theme and updates

- Click **EN** or **BG** at the bottom of the sidebar. Click **Restart now** to apply the language.
- Click the sun or moon icon to change the theme.
- Click **⋯** at the top right for **User guide** (**F1**), **Server connection…**, **Check for updates…** and **Exit**.
- **Ctrl+1** shows the orders, **Ctrl+2** the products and **Ctrl+3** the sessions. Choose a client first.
