# Packing Tool — User guide

## Part 1 — Daily work

### 1. What Packing Tool does

Packing Tool is where you pack the orders on a packing list. Fulfilment makes the packing lists for each client. You do not make them here.

The steps are:

1. Fulfilment makes the packing list and saves it in the session's `packing_lists` folder.
2. Packing Tool shows the list in **Sessions**.
3. You start the session. Packer Mode opens, and you scan each order and each item.
4. When the list is done, you end the session. Packing Tool saves a report.

### 2. Start the app and choose a worker

1. Open **Packing Tool**. Its window title and sidebar say **Packer Assistant**. The first screen asks **Who is packing?** The worker who was active last is at the top.
2. Click your name, or press the number beside it (**1** to **9**). **Enter** picks the highlighted name, and the arrow keys move it. The row says **Opening…** for a moment, then the **Packing** page opens. Scanning a barcode on this screen picks nobody.
3. If your name is not listed, click **+ New worker**, type your name and click **Create**.
4. To close the app from this screen, click **Quit**. Once you are in, click **Switch** beside your name at the bottom of the sidebar to choose another worker.

![The worker list with three workers and the + New worker button](img/en/workers.png)

The bottom of the sidebar shows the connection, the language and the theme:

- **Server connected**, with the path of the file server, means this PC can reach the server. If it says **Server unreachable**, see section 12.
- Click **EN** or **BG** to change the language. Click the sun or moon icon to change the theme.

### 3. Open a session and start packing

A session is one packing list for one client. When no list is open, the **Packing** page shows **To pack**: the lists of every client.

- **Continue** holds lists somebody started and did not finish. Click **Continue**. If the PC that had a list stopped responding, the button says **Take over…** and the app asks before it takes over.
- **Waiting** holds lists nobody has packed yet. Click **Start**.
- **Being packed** holds lists open on another PC. The row names the worker and the PC.

You do not choose the client first: the button does it. To see fewer lists, click **All clients** in the top bar and pick a client, or type in **Find a list** (Ctrl+K). You can also double-click a row. In each group the oldest list is at the top. The page reads the lists again every 2 minutes; click the refresh button or press **F5** to read them now.

The page shows lists made or worked on in the last 14 days. Older ones are on the **Sessions** page, where you can find any session:

1. Click **Sessions** in the sidebar.
2. Choose the client in the top bar.
3. Find the session you need. A session that nobody has packed yet shows **Not started**.
4. Double-click the session. You can also click it and then click **Start packing** in the panel on the right.

After either way, Packer Mode opens and says **Scan an order barcode**.

![The Packing page with no list open, showing the lists of every client](img/en/packing.png)

### 4. Pack an order

Packer Mode has one order open at a time. Scan the order first, then its items.

1. Scan the order barcode. The scanner types into the box **Order number or SKU**. If you type the number yourself, press Enter.
2. The order opens. Each line shows how many units are packed and how many are needed. A full line says **done**.
3. Scan the barcode of each item. Each scan packs one unit. The banner names the product and its count, for example **Day cream 50 ml — 2 of 3**.
4. When every line is complete, the banner says **Order 100002161 packed. Scan the next order.** Scan the next order.
5. A green dot in the box means **Ready to scan**. The box says **Scanner disabled** when scanning is paused, for example while a question is open.

While no order is open, the screen under the banner shows what is next:

- **Left to pack**: the number of orders still to pack, one line per courier. Skipped orders are not counted.
- **Come back to these**: skipped orders with their reason, and orders left half packed (**Started**). **Open order** does the same as scanning its barcode.
- **Last packed**: the newest packed order. **Reopen order** asks first, then the order starts again from zero.

![Packer Mode waiting for an order, with the banner Scan an order barcode](img/en/packer-start.png)

![Order #100002161 with two items complete and two still pending](img/en/packer-scanning.png)

### Choose how the order looks

The view button in the top bar, beside **Exit packing**, opens a list of views. A view changes only how the order is drawn. Scanning and the keys work the same in all of them.

**Close-up** is for a station where you sit at the screen. It is saved on this PC, for whoever works there.

- The products are in small lines, so about twice as many fit. A note for the order is a yellow line above them.
- On the left is the list of orders: **Left**, **Skipped** and **Packed**. On a small screen these are under one button. When no order is open, click an order to open it, or a packed one to reopen it. The app asks before it reopens.
- On the right are the order's number, courier, country, box and tags, the time on this order and the last scans.

The other four views are read from a distance. The app remembers which one each worker uses.

- **Table**: one line per product, with your history beside it.
- **Bench to box**: what is still on the bench on the left, what is in the box on the right.
- **Tiles**: one tile per unit. A line with more than 12 units shows a number instead.
- **Big count**: the count of the last product in very large type, with all lines below.

### 5. Confirm by hand, undo, and Force confirm

Some items cannot be scanned. Every line that is not full has a **+1 by hand** button. Click the line itself to get its other buttons in the bar at the bottom.

- **+1 by hand** packs one unit of that line without a scan. Use it only when the barcode cannot be scanned. The buttons wait a second after each press, so a double click cannot pack two units. **Undo** beside the message takes the unit back.
- The last unit of an order takes two presses. The button changes to **Press again to finish**, because a finished order cannot be undone, only reopened and packed again.
- On a line with more than 5 units, **All** with the number left asks the same question as **Force confirm**.
- **Confirm selected** (or F4) does the same as **+1 by hand** for the clicked line.
- **Undo** takes one unit of that line back. It is dimmed when nothing is packed on it.
- **Undo last** (or F2) takes back the last unit you packed, without clicking a line.
- **Force confirm** packs all the remaining units of the line at once. It appears only on lines with more than 5 units. The app asks first, with the question **Force confirm** and the number of units. Click **Force confirm** to agree, or **Cancel** to stop. The scanner is off until you answer. The app says it cannot be undone.

![The Force confirm question for 01-FACE-1002, with Cancel and Force confirm](img/en/packer-force.png)

> **Important:** Use **Force confirm** only when the units are really in the order. You cannot take them back.

A **Map SKU** button on a line means no barcode is mapped to that SKU yet. See Part 2, "Map a SKU from Packer Mode".

### 6. Extra and No match

Two warnings look alike, but they mean different things.

**Extra** means the item is in this order, but all of its units are already packed, and you scanned it again.

1. The banner says **Extra item scanned — keep it or remove it**. A yellow panel, **Extra items scanned**, lists the SKU with the word **Extra** and a count.
2. Click **Keep** if the unit really belongs in this order. Click **Remove** if you scanned it by mistake.
3. Each click clears one unit. The app keeps only the count, not which button you clicked.
4. The order does not close while an extra is left. The banner says **Review the extra items before this order can close**.

![Packer Mode with the Extra panel under the items, showing a SKU scanned again with Keep and Remove](img/en/packer-extra.png)

**No match** means the barcode is not an item of this order, and the SKU mapping does not turn it into one. The banner says **Unknown SKU 0000000000000 — scan again or map it**, and the scan appears as a row marked **No match** with the text **Not a SKU or barcode this client knows**. Only the latest unmatched code is shown. **Show all** lists the others.

1. Look at the product. If it is the wrong product, or a product from another order, set it aside.
2. If it is an item of this order, but its barcode is not in the mapping, click **Map barcode…** on the row. A small window asks **Which product is this barcode?** and lists the lines of this order that are not packed yet. Click the product, then **Save as** its SKU. The mapping is saved for every PC and the scan counts at once. The scanner is off while the window is open.

![Packer Mode with a No match row for barcode 0000000000000 and its Map barcode button](img/en/packer-nomatch.png)

### 7. Skip an order and end the session

1. If an order cannot be finished now, click **Skip order** at the bottom of the screen, or press Esc. The order goes into the history as **Skipped**. The units you already packed on it are kept, and you can scan the next order.
2. Scan a skipped order again when you can finish it, or click **Open order** beside it on the waiting screen. It is packed as usual.
3. When every order is packed, the panel says **Session complete** with the totals, for example "5 of 5 orders packed, 17 items.", and offers **End session** and **Exit packing**.
4. Click **End session**, or press Ctrl+E. If something is left to look at (orders not packed or skipped, lines confirmed by hand or forced, extra or unknown scans), Packing Tool lists it first. Click **Back to packing** to deal with it, or **End anyway**. Packing Tool then saves a report in the session's `reports` folder and closes the session.

> **Note:** You can end a session before every order is packed. The session is then recorded as **Paused**.

![The Session complete panel with End session and Exit packing](img/en/packer-complete.png)

### 8. Leave, come back and take over

1. Click **Exit packing** to go back to the **Packing** page. The session stays open. The orders you packed are saved.
2. To return to Packer Mode, click **Start packing** at the top of the **Packing** page.
3. Only one session can be open on this PC. To open another, click **End session** first.
4. If another PC takes over the list while you are packing, the page says **This list is open on another PC**. The scanner stops. Click **Exit packing**. The orders you packed here up to now are saved.
5. A session shows **Stale** in the **Sessions** list when the PC that had it has not answered for two minutes. Double-click the session. The app asks **Take over** and the session name. Click **Take over and resume** only when the other PC has really stopped. Click **Cancel** to leave the session alone.

### 9. The open list

The top of the **Packing** page shows the list's name and how much is left, for example **82 orders left** of 120, the items packed and any skipped orders. Two tabs on the right switch what is below:

- **Orders** lists every order. Typing in **Filter orders** in the top bar (Ctrl+K) always shows this tab. The client and the list's name are at the top left. While a list is open, picking another client or list only tells you to end this one first.
- Right-click an order to open it in packing (or **Reopen order** when it is packed), to see only its courier's orders (**Clear filter** brings the rest back), or to copy its number (Ctrl+C on a selected order does the same). A row in **To pack** and in **Sessions** has a right-click menu too.
- **Products** shows **By courier** (how many orders are done for each courier) and **SKU summary** (each SKU with its **Total qty**, **Packed qty** and **Left**). The **Status** column says **Pending**, **Partial** or **Packed**.

![The Products tab of an open list, with the couriers and the SKU summary](img/en/products.png)

### 10. Sessions and session details

1. Click **Sessions** in the sidebar.
2. Use the tabs **All**, **Open**, **Finished** and **Abandoned** to filter the list. To find a session, type in **Search sessions**.
3. The list shows the last 30 days. To change that, click **Last 30 days**, then pick **All dates** or set **From** and **To**.
4. The list refreshes every 2 minutes. To refresh it now, click the arrows button or press **F5**. Its tooltip says when the list was last refreshed.
5. The **Status** column says **Not started**, **Packing**, **Paused**, **Stale**, **Packed** or **Abandoned**. A session is **Packed** when every order is packed. It is **Paused** when it was left or ended before that.
6. The legend at the bottom says **Set by a person** for a solid dot, and **Inferred by the system** for a hollow dot.
7. Double-click a finished session, or select it and click **View details**. The details page starts with the number of orders and items, the worker, the PC and the times. Click **More numbers** for the timings and the scan counts.
8. Orders that had a forced confirm, an extra scan or an unknown scan are listed first. Click **To check** to see only those.
9. To save the details as an Excel file, click **Export Excel**. To go back, click **Sessions** at the top.

![The Sessions page with a completed, a paused and a not started session](img/en/sessions.png)

![Session details of a completed session, with the worker, the PC, the times and the counts](img/en/session-details.png)

### 11. Language, theme and updates

- Click **EN** or **BG** at the bottom of the sidebar to change the language.
- Click the sun or moon icon at the bottom of the sidebar to change the theme.
- Click ⋯ at the top right of the **Packing** or **Sessions** page. The menu has **User guide**, **Server connection…**, **Check for updates…** and **Exit**.
- Press **Ctrl+1** for **Packing** (the **Orders** tab), **Ctrl+2** for its **Products** tab and **Ctrl+3** for **Sessions**.

### 12. When something goes wrong

Each message below is the text the app shows.

#### Server unreachable

The banner says **Server unreachable**, with the path of the server and the time it stopped answering. **Sessions cannot be opened or ended until it answers.**

1. Click **Retry**.
2. If it still fails, click ⋯, then **Server connection…**, and check the path.
3. If it still fails, ask the person who looks after the server.

#### Progress not saved — check the network

The banner **Progress not saved — check the network** means the app could not write your progress to the file server. **Scanning continues**, but the progress is not yet on the server.

1. Keep scanning, and check the network.
2. Tell the person who looks after the server if the banner stays. It goes away when the save works again.

#### This list is open on another PC

Another PC has taken over the list. Click **Exit packing**. The orders you packed here up to now are saved. See section 8.

#### Order 100002149 is already packed

The order was packed before. Do not pack it again. Scan the next order. If it has to be packed again, for example because something was wrong in the box, click **Reopen order**. It starts again from zero. In a list that is already packed, open **Sessions**, then **View details**, and click **Open to reopen an order** first.

#### No order matches 123

The number you scanned is not in this packing list. Check it and scan it again.

#### 100002150 is an order. Finish or skip 100002161 first.

You scanned another order while one is open. Finish the open order, or click **Skip order**, and then scan the new one.

#### 2026-10-16_3 is open on this PC. End it before opening another.

Only one session can be open on this PC. Click **End session**, then open the other session.

---

## Part 2 — Setting up

### Workers

1. On the first screen, click **+ New worker**, type a name in the box and click **Create**. A name can be up to 24 characters.
2. The app refuses a name with these messages:
   - **Enter a name.** The box is empty.
   - **Use letters, numbers, spaces, dots, hyphens or apostrophes.** The name has other characters.
   - **There’s already a worker called Maria. Pick it in the list, or add a surname.** A worker with that name already exists. The comparison ignores capital letters.

### SKU mapping

A mapping links a product barcode to the internal SKU of the packing list. When you scan a mapped barcode, Packing Tool counts it as that SKU. The mappings are saved on the file server, and every PC uses them.

1. Click **SKU mapping** at the bottom of the sidebar.
2. Click **Add mapping**. Scan or type the product barcode in **Scan or type barcode**, then type the SKU in **Internal SKU**. Click **Add**.
3. To change a mapping, click the pencil icon, **Edit**. To remove one, click the trash icon, **Delete**, and confirm.
4. Use **Search barcode or SKU** to find a mapping.
5. Click **Save**. The page says **Saved. Every PC now uses these mappings.** Until you save, the page shows **Unsaved:** with the number of changes.
6. To drop your changes and load the copy on the server, click **Reload from server**, then **Discard and reload**.
7. To leave with unsaved changes, click **Cancel**. The app asks **Discard unsaved changes?**. Click **Keep editing** to stay, or **Discard** to leave.

If the barcode is already mapped to another SKU, the page says **This barcode already maps to** that SKU, and does not add it.

![The SKU mapping page with three mappings and the Add mapping button](img/en/sku-mapping.png)

If the file server cannot be reached, the page shows **Couldn’t save to the file server.** Your changes stay on the page. Click **Try again**. If the list cannot be read, the page says **Couldn’t load the mappings.** Click **Retry**.

### Map a SKU from Packer Mode

Use this when a scan has no mapping. The page opens over Packer Mode, and the add is saved at once.

1. On an item line with a **Map SKU** button, click it. The SKU is filled in and cannot be changed. Scan or type the product barcode, then click **Add**.
2. **Map barcode…** on a **No match** row opens a small window over the order (see Part 1, "Extra and No match"). If the barcode already maps to another SKU, the window says so, and the button changes to **Replace with** your pick. **Another SKU…** opens the SKU mapping page with the barcode filled in: type the SKU, or pick any line of this order. If the SKU is not on this order, the page says **Not on this order. Pick one of the lines below.**
3. Click **Back to packing** to leave without a change.

![The SKU mapping page opened from Packer Mode, with the SKU 01-FACE-1002 filled in](img/en/quick-map.png)

Getting help: click ⋯ and then **User guide**, or press **F1**, to open this guide.
