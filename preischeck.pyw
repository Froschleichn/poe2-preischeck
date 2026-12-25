"""PoE2 Preischeck: Item hovern, Hotkey drücken, Preis sehen."""
import json
import logging
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox

import core
import tray
import winput

HERE = Path(__file__).resolve().parent
DEFAULTS = {"hotkey": "alt+d", "suche_hotkey": "alt+f", "liga": "auto", "toleranz": 0.9, "maxroll": 0.9, "angebote": "securable",
            "fenstertitel": "Path of Exile 2"}

BG, PANEL, LINE = "#14120e", "#1f1c16", "#6b5a35"
TEXT, DIM, GOLD, GREEN, RED = "#d8d2c4", "#8f8878", "#e3c98a", "#7fc46b", "#d0705c"
RARITY = {"Normal": "#c8c8c8", "Magic": "#8888ff", "Rare": "#ffff77", "Unique": "#d07a35", "Gem": "#1ba29b",
          "Currency": "#d6c08a"}
F = "Segoe UI"


def load_config():
    path = HERE / "config.json"
    cfg = dict(DEFAULTS)
    if path.exists():
        cfg.update(json.loads(path.read_text("utf8")))
    else:
        path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), "utf8")
    return cfg


class Overlay:
    def __init__(self, app):
        self.app = app
        self.win = tk.Toplevel(app.root, bg=LINE)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        winput.no_activate(self.win)
        self.body = tk.Frame(self.win, bg=BG, padx=12, pady=10)
        self.body.pack(padx=1, pady=1, fill="both", expand=True)
        self.visible = False
        self.anchor = (0, 0)
        self.token = 0
        self.rows = []

    # --- Fenster
    def show(self):
        self.win.update_idletasks()
        width, height = self.win.winfo_reqwidth(), self.win.winfo_reqheight()
        x0, y0, x1, y1 = winput.work_area(*self.anchor)
        cx, cy = self.anchor
        # Neben die Maus, auf die Seite mit mehr Platz; Item-Tooltips liegen meist mittig über dem Item
        x = cx + 40 if cx + 40 + width <= x1 else cx - 40 - width
        x = max(x0, min(x, x1 - width))
        y = max(y0, min(cy - height // 3, y1 - height))
        self.win.geometry(f"+{x}+{y}")
        if not self.visible:
            self.win.deiconify()
            self.visible = self.app.hotkeys.overlay_open = True
            self.was_down = True
            self.watch_clicks()
        self.win.lift()

    def hide(self):
        self.token += 1
        self.visible = self.app.hotkeys.overlay_open = False
        self.win.withdraw()

    def watch_clicks(self):
        """Klick außerhalb schließt das Fenster."""
        if not self.visible:
            return
        down = winput.is_down(0x01)
        if down and not self.was_down:
            x, y = winput.cursor()
            wx, wy = self.win.winfo_rootx(), self.win.winfo_rooty()
            inside = wx <= x < wx + self.win.winfo_width() and wy <= y < wy + self.win.winfo_height()
            if not inside and not self.app.search.contains(x, y):
                self.hide()
                return
        self.was_down = down
        self.win.after(30, self.watch_clicks)

    def clear(self):
        for c in self.body.winfo_children():
            c.destroy()

    def label(self, parent, text, color=TEXT, size=9, bold=False, **pack):
        lb = tk.Label(parent, text=text, fg=color, bg=parent["bg"], font=(F, size, "bold" if bold else "normal"),
                      justify="left", anchor="w", wraplength=self.px(400))
        lb.pack(**({"anchor": "w"} | pack))
        return lb

    def px(self, n):
        return int(n * self.win.winfo_fpixels("1i") / 96)

    def button(self, parent, text, cmd, **pack):
        b = tk.Label(parent, text=text, fg=GOLD, bg="#33291a", font=(F, 9, "bold"), padx=10, pady=4, cursor="hand2")
        b.bind("<Button-1>", lambda e: cmd())
        b.pack(**pack)
        return b

    # --- Inhalt
    def message(self, text, color=TEXT):
        self.clear()
        self.label(self.body, text, color, 10)
        self.show()

    def start(self, text):
        self.token += 1
        self.anchor = winput.cursor()
        svc = self.app.service
        if not svc:
            return self.message(self.app.status_text, DIM)
        if not text:
            return self.message("Kein Item unter der Maus.", DIM)
        try:
            it = core.parse_item(text, svc.data)
        except core.PriceError as e:
            return self.message(str(e), RED)
        self.open_item(it, svc.filters(it))

    def open_item(self, it, filters, auto=True):
        self.item, self.filters = it, filters
        self.bulk = self.app.service.is_bulk(it)
        self.draw_item()
        self.show()
        if auto:
            self.run(self.initial_job, it, self.filters)
        else:
            self.set_status("Mods im Suchfeld dazusuchen (z. B. „life 80“), dann „Suchen“.")

    def start_search(self, it, anchor):
        """Item aus der Direktsuche. Basen und Klassen ohne Mods sagen nichts aus, die warten auf „Suchen“."""
        self.token += 1
        self.anchor = anchor
        self.open_item(it, core.search_filters(it, self.app.service.tolerance), it.rarity != "Rare")

    def add_mod(self, f):
        self.token += 1
        old = next((x for x in self.filters if x.id == f.id), None)
        if old:
            self.filters[self.filters.index(old)] = f
        else:
            self.filters.insert(0, f)
        self.open_item(self.item, self.filters, False)

    def draw_item(self):
        it = self.item
        self.clear()
        head = tk.Frame(self.body, bg=BG)
        head.pack(fill="x")
        self.label(head, it.name, RARITY.get(it.rarity, TEXT), 12, True, side="left")
        self.button(head, "×", self.hide, side="right")
        sub = [it.base if it.base != it.name else None, f"ilvl {it.ilvl}" if it.ilvl else None,
               f"Stapel {it.stack}" if it.stack > 1 else None, None if it.identified else "nicht identifiziert",
               "korrumpiert" if it.corrupted else None]
        self.label(self.body, " · ".join([s for s in sub if s] + [self.app.service.league]), DIM)
        self.price_box = tk.Frame(self.body, bg=PANEL, padx=10, pady=8)
        self.price_box.pack(fill="x", pady=(8, 0))
        self.ninja_lb = tk.Label(self.price_box, bg=PANEL, fg=GOLD, font=(F, 13, "bold"), justify="left", anchor="w")
        self.ninja_sub = tk.Label(self.price_box, bg=PANEL, fg=DIM, font=(F, 9), justify="left", anchor="w")
        self.trade_lb = tk.Label(self.price_box, bg=PANEL, fg=GOLD, font=(F, 13, "bold"), justify="left", anchor="w")
        self.status = self.label(self.price_box, "Suche …", DIM)
        self.rows = []
        if not self.bulk:
            self.draw_filters()
        self.list_box = tk.Frame(self.body, bg=BG)
        self.list_box.pack(fill="x", pady=(6, 0))

    def draw_filters(self):
        box = tk.Frame(self.body, bg=BG)
        box.pack(fill="x", pady=(8, 0))
        for f in self.filters:
            row = tk.Frame(box, bg=BG)
            row.pack(fill="x")
            if f.kind == "unknown":
                self.label(row, f"    {f.label}  (nicht suchbar)", "#5e594e", side="left")
                continue
            mark = tk.Label(row, bg=BG, font=("Segoe UI Symbol", 10), width=2, cursor="hand2")
            text = tk.Label(row, text=f.label, bg=BG, font=(F, 9), anchor="w", justify="left", cursor="hand2",
                            wraplength=self.px(300))
            mark.pack(side="left")
            text.pack(side="left")

            def paint(f=f, mark=mark, text=text):
                mark.config(text="☑" if f.on else "☐", fg=GOLD if f.on else DIM)
                text.config(fg=TEXT if f.on else DIM)

            def toggle(_e, f=f, paint=paint):
                f.on = not f.on
                paint()

            paint()
            for wdg in (mark, text):
                wdg.bind("<Button-1>", toggle)
            if f.limit is not None:
                self.draw_stepper(row, f, paint)
        bar = tk.Frame(self.body, bg=BG)
        bar.pack(fill="x", pady=(8, 0))
        self.button(bar, "Suchen", self.search_again, side="left")
        self.label(bar, "  Häkchen und Mindestwerte anpassbar", DIM, 8, side="left")

    def draw_stepper(self, row, f, paint):
        val = tk.Label(row, bg=PANEL, fg=TEXT, font=(F, 9), width=8)

        def update():
            val.config(text=f"{'≤' if f.upper else '≥'} {f.limit:g}")

        def step(direction):
            size = 0.1 if abs(f.value) < 5 and f.value % 1 else max(1, round(max(abs(f.value), abs(f.limit)) * 0.05))
            # vom krummen Startwert (z. B. 2.7) erst auf die nächste ganze Zahl
            new = f.limit + direction * size
            f.limit = round(new, 1) if size < 1 else (int(-(-f.limit // 1)) if direction > 0 and f.limit % 1 else
                                                      int(f.limit // 1) if f.limit % 1 else int(new))
            f.on = True
            update()
            paint()

        minus = tk.Label(row, text=" − ", bg=BG, fg=GOLD, font=(F, 10, "bold"), cursor="hand2")
        plus = tk.Label(row, text=" + ", bg=BG, fg=GOLD, font=(F, 10, "bold"), cursor="hand2")
        for wdg in (plus, val, minus):
            wdg.pack(side="right")
        minus.bind("<Button-1>", lambda e: step(-1))
        plus.bind("<Button-1>", lambda e: step(1))
        val.bind("<MouseWheel>", lambda e: step(1 if e.delta > 0 else -1))
        update()

    # --- Abfragen (laufen im Hintergrund, zeichnen nur über die Queue)
    def run(self, job, *args):
        token = self.token

        def ui(fn, *a):
            self.app.post(lambda: fn(*a) if token == self.token and self.visible else None)

        def work():
            try:
                job(ui, *args)
            except core.PriceError as e:
                ui(self.set_status, str(e), RED)
            except Exception:
                logging.exception("Abfrage fehlgeschlagen")
                ui(self.set_status, "Unerwarteter Fehler, Details in fehler.log", RED)
        threading.Thread(target=work, daemon=True).start()

    def initial_job(self, ui, it, filters):
        svc = self.app.service
        try:
            price = svc.ninja_price(it)
        except core.PriceError as e:
            logging.warning("poe.ninja: %s", e)
            price = None
        if price:
            ui(self.show_ninja, price, svc.fmt(price[0]), svc.fmt(price[1]), svc.fmt(price[0] * it.stack),
               svc.divine_share(price[0]))
        if self.bulk:
            if price:
                ui(self.set_status, "")
            else:
                self.finish(ui, svc.exchange(it, lambda s: ui(self.set_status, s)))
        else:
            self.finish(ui, svc.search(it, filters, False, lambda s: ui(self.set_status, s)))

    def search_again(self):
        self.token += 1
        self.set_status("Suche …")
        self.run(lambda ui: self.finish(ui, self.app.service.search(
            self.item, self.filters, True, lambda s: ui(self.set_status, s))))

    def finish(self, ui, result):
        svc = self.app.service
        rows = []
        for x in result.listings:
            same = x.exalted is None or svc.best_unit(x.exalted)[1].lower() == x.currency
            rows.append((f"{x.amount:g} {x.currency}", "" if same else svc.fmt(x.exalted), x.info, x.age))
        ui(self.show_result, result, svc.fmt(result.cheapest), svc.fmt(result.typical), rows)

    def set_status(self, text, color=DIM):
        self.status.config(text=text, fg=color)
        self.show()

    def show_ninja(self, price, low, high, stack, divine=""):
        lo, hi, trend = price
        self.ninja_lb.config(text=low if hi - lo < 0.01 * hi else f"{low} – {high}")
        self.ninja_lb.pack(anchor="w", before=self.status)
        sub = "Marktpreis (poe.ninja)"
        if self.item.stack > 1:
            sub = f"pro Stück · Stapel: {stack} · poe.ninja"
        if divine:
            sub = f"≈ {divine} · {sub}"
        if trend is not None:
            sub += f" · 7 Tage {trend:+.0f} %"
        self.ninja_sub.config(text=sub)
        self.ninja_sub.pack(anchor="w", before=self.status)
        self.show()

    def show_result(self, result, cheapest, typical, rows):
        for c in self.list_box.winfo_children():
            c.destroy()
        if not rows:
            self.trade_lb.pack_forget()
            self.set_status("Keine Angebote gefunden. Häkchen entfernen oder Werte senken.", DIM)
            return
        self.trade_lb.config(text=f"ab {cheapest}  ·  typisch {typical}")
        self.trade_lb.pack(anchor="w", before=self.status)
        total = f"{result.total}+" if result.total >= 10000 else str(result.total)
        note = f" · {result.note}" if result.note else ""
        self.status.config(text=f"{total} Angebote{note}\n„typisch“ = Mitte der {len(rows)} günstigsten", fg=DIM)
        for i, row in enumerate(rows):
            for j, cell in enumerate(row):
                tk.Label(self.list_box, text=cell, bg=BG, fg=TEXT if j == 0 else DIM, font=(F, 9),
                         anchor="w").grid(row=i, column=j, sticky="w", padx=(0, 16))
        b = tk.Label(self.list_box, text="Auf der Trade-Seite öffnen", bg=BG, fg=GOLD, font=(F, 9, "underline"),
                     cursor="hand2")
        b.bind("<Button-1>", lambda e: webbrowser.open(result.url))
        b.grid(row=len(rows), column=0, columnspan=4, sticky="w", pady=(4, 0))
        self.show()


class SearchWindow:
    """Direktsuche: Namen tippen, Pfeiltasten und Enter oder Klick."""

    def __init__(self, app):
        self.app, self.win, self.hits = app, None, []

    def build(self):
        self.win = tk.Toplevel(self.app.root, bg=BG, padx=12, pady=10)
        self.win.title("Item suchen")
        self.win.attributes("-topmost", True)
        self.win.resizable(False, False)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.text = tk.StringVar()
        self.entry = tk.Entry(self.win, textvariable=self.text, bg=PANEL, fg=TEXT, insertbackground=GOLD, relief="flat",
                              font=(F, 12), width=46)
        self.entry.pack(fill="x", ipady=5)
        self.list = tk.Listbox(self.win, bg=BG, fg=TEXT, selectbackground="#4a3b20", selectforeground=GOLD, height=12,
                               relief="flat", highlightthickness=0, activestyle="none", font=(F, 10),
                               exportselection=False)
        self.list.pack(fill="both", expand=True, pady=(8, 4))
        self.hint = tk.Label(self.win, bg=BG, fg=DIM, font=(F, 9), anchor="w", justify="left")
        self.hint.pack(fill="x")
        self.text.trace_add("write", lambda *a: self.refresh())
        self.entry.bind("<Down>", lambda e: self.move(1))
        self.entry.bind("<Up>", lambda e: self.move(-1))
        self.entry.bind("<Return>", lambda e: self.choose())
        self.list.bind("<ButtonRelease-1>", lambda e: self.choose())
        self.win.bind("<Escape>", lambda e: self.close())

    def open(self):
        if not self.win:
            self.build()
            x0, y0, x1, y1 = winput.work_area(*winput.cursor())
            self.win.geometry(f"+{x0 + (x1 - x0) // 4}+{y0 + (y1 - y0) // 5}")
        self.win.deiconify()
        self.win.lift()
        self.win.update_idletasks()
        winput.user32.SetForegroundWindow(winput.user32.GetParent(self.win.winfo_id()))
        self.entry.focus_force()
        self.entry.selection_range(0, "end")
        self.refresh()

    def close(self):
        """Suche und Preisfenster schließen, Fokus zurück ans Spiel."""
        self.win.withdraw()
        self.app.overlay.hide()
        if self.app.hotkeys.game:
            winput.user32.SetForegroundWindow(self.app.hotkeys.game)

    def contains(self, x, y):
        if not self.win or not self.win.winfo_viewable():
            return False
        wx, wy = self.win.winfo_x(), self.win.winfo_y()  # samt Titelleiste
        right = self.win.winfo_rootx() + self.win.winfo_width()
        return wx <= x < right + 8 and wy <= y < self.win.winfo_rooty() + self.win.winfo_height() + 8

    def mods_possible(self):
        ov = self.app.overlay
        return ov.visible and getattr(ov, "item", None) is not None and not ov.bulk

    def refresh(self):
        svc = self.app.service
        self.list.delete(0, "end")
        if not svc:
            self.hits = []
            self.hint.config(text=self.app.status_text)
            return
        mods = self.mods_possible()
        self.hits = svc.data.find(self.text.get(), mods)
        for label, kind, _ in self.hits:
            self.list.insert("end", f"{label}   [{kind}]")
        if self.hits:
            self.list.selection_set(0)
        self.hint.config(text="Mods für das offene Item: Text und Mindestwert, z. B. „life 80“" if mods else
                         "Name eintippen, z. B. „mageblood“, „divine“ oder „rings“")

    def move(self, step):
        if self.hits:
            cur = (self.list.curselection() or (0,))[0]
            new = max(0, min(len(self.hits) - 1, cur + step))
            self.list.selection_clear(0, "end")
            self.list.selection_set(new)
            self.list.see(new)
        return "break"

    def choose(self):
        cur = self.list.curselection()
        if not cur or cur[0] >= len(self.hits):
            return
        _, kind, obj = self.hits[cur[0]]
        ov = self.app.overlay
        if kind == "Mod":
            ov.add_mod(obj)
        else:
            ov.start_search(obj, (self.win.winfo_rootx() + self.win.winfo_width() - 20,
                                  self.win.winfo_rooty() + self.win.winfo_height() // 3))
        self.text.set("")
        self.entry.focus_set()


class App:
    def __init__(self, cfg):
        self.cfg, self.service = cfg, None
        self.queue = queue.Queue()
        self.root = tk.Tk()
        self.root.title("PoE2 Preischeck")
        self.root.configure(bg=BG, padx=18, pady=14)
        self.root.resizable(False, False)
        self.root.report_callback_exception = lambda *e: logging.error("Oberfläche", exc_info=e)
        self.status_text = "Lade Spieldaten …"
        tk.Label(self.root, text="PoE2 Preischeck", bg=BG, fg=GOLD, font=(F, 13, "bold")).pack(anchor="w")
        self.info = tk.Label(self.root, text=self.status_text, bg=BG, fg=TEXT, font=(F, 10), justify="left")
        self.info.pack(anchor="w", pady=(4, 0))
        b = tk.Label(self.root, text="Item suchen", bg="#33291a", fg=GOLD, font=(F, 10, "bold"), padx=12, pady=5,
                     cursor="hand2")
        b.bind("<Button-1>", lambda e: self.search.open())
        b.pack(anchor="w", pady=(10, 0))
        tk.Label(self.root, text="Minimieren legt das Tool neben die Uhr (Tray), Schließen beendet es.", bg=BG,
                 fg=DIM, font=(F, 9)).pack(anchor="w", pady=(6, 0))
        self.hotkeys = winput.HotkeyThread(
            cfg["hotkey"], cfg["suche_hotkey"], cfg["fenstertitel"],
            lambda text: self.post(lambda: self.overlay.start(text)), lambda: self.post(self.search.open),
            lambda: self.post(self.overlay.hide), lambda key: self.post(lambda: self.hotkey_taken(key)))
        self.search = SearchWindow(self)
        icon = HERE / "icon.ico"
        self.root.iconbitmap(default=str(icon))
        self.tray = tray.Tray(icon, f"PoE2 Preischeck ({cfg['hotkey'].upper()})", [
            ("Öffnen", lambda: self.post(self.show_window)), ("Item suchen", lambda: self.post(self.search.open)),
            ("Beenden", lambda: self.post(self.quit))])
        self.tray.start()
        self.root.bind("<Unmap>", self.on_unmap)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.overlay = Overlay(self)
        self.hotkeys.start()
        threading.Thread(target=self.load, daemon=True).start()
        self.root.after(20, self.pump)

    def post(self, fn):
        self.queue.put(fn)

    def on_unmap(self, event):
        if event.widget is self.root and self.root.state() == "iconic" and self.tray.visible:
            self.root.withdraw()  # aus der Taskleiste nehmen, das Tray-Symbol bleibt

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def quit(self):
        self.tray.stop()
        self.root.destroy()

    def pump(self):
        try:
            while True:
                self.queue.get_nowait()()
        except queue.Empty:
            pass
        except Exception:
            logging.exception("Oberfläche")
        try:
            self.root.after(20, self.pump)
        except tk.TclError:
            pass  # gerade beendet

    def set_info(self, text, color=TEXT):
        self.status_text = text
        self.info.config(text=text, fg=color)

    def load(self):
        try:
            svc = core.PriceService(self.cfg["liga"], self.cfg["toleranz"], self.cfg["angebote"], self.cfg["maxroll"])
            svc.divine_rate  # Kurse vorladen
        except core.PriceError as e:
            msg = f"{e}\nNeuer Versuch in 30 s."
            self.post(lambda: self.set_info(msg, RED))
            threading.Timer(30, self.load).start()
            return
        except Exception:
            logging.exception("Start")
            self.post(lambda: self.set_info("Start fehlgeschlagen, Details in fehler.log", RED))
            return

        def ready():
            self.service = svc
            if not self.hotkeys.warned:
                self.set_info(f"Bereit. Item hovern und {self.cfg['hotkey'].upper()} drücken.\n"
                              f"Direkt suchen im Spiel: {self.cfg['suche_hotkey'].upper()}\nLiga: {svc.league}")
        self.post(ready)

    def hotkey_taken(self, key):
        self.set_info(f"{key.upper()} ist schon von einem anderen Programm belegt.\n"
                      "Anderen Hotkey in config.json eintragen und neu starten.", RED)


def main():
    log = logging.FileHandler(HERE / "fehler.log", encoding="utf8", delay=True)  # Datei erst beim ersten Fehler
    logging.basicConfig(handlers=[log], level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    winput.dpi_aware()
    try:
        if winput.already_running():
            if tray.show_running():
                return
            raise ValueError("PoE2 Preischeck läuft schon.")
        app = App(load_config())
    except ValueError as e:  # auch kaputte config.json oder ungültiger Hotkey
        messagebox.showerror("PoE2 Preischeck", str(e))
        sys.exit(1)
    except Exception as e:
        logging.exception("Start")
        messagebox.showerror("PoE2 Preischeck", f"Start fehlgeschlagen: {e}")
        sys.exit(1)
    app.root.mainloop()


if __name__ == "__main__":
    main()
