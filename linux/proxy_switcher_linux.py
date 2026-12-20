"""TetherVPN for RED OS. All Tk calls stay on the main thread."""
from __future__ import annotations

import argparse
import queue
import signal
import sys
import threading
import time
import tkinter as tk
from contextlib import nullcontext, suppress
from pathlib import Path
from tkinter import messagebox
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageTk

import phone
from network_manager import NetworkManager


ICON = Path(__file__).with_name("app_icon.png")
DEMO_PHONE = ("192.168.43.1", 8080)
BG, CARD, LINE = "#1A1B1E", "#25262B", "#373A40"
TEXT, MUTED, PRIMARY = "#F1F3F5", "#ACB0BE", "#4F46E5"
GREEN, RED, AMBER, BLUE = "#10B981", "#EF4444", "#F8C56D", "#79CAFF"
FONT = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
MONO = "Consolas" if sys.platform == "win32" else "DejaVu Sans Mono"


class TetherVPNApp(ctk.CTk):
    def __init__(self, demo: bool = False):
        ctk.set_appearance_mode("dark")
        super().__init__()
        self.demo_only = self.demo = demo
        self.manager = None if demo else NetworkManager()
        self.recovery = bool(self.manager and self.manager.pending())
        self.connected: Optional[tuple[str, int]] = None
        self.busy = self.closing = self.stopped = False
        self.events: queue.SimpleQueue[Callable] = queue.SimpleQueue()
        self.tray = None
        self.saved_fields = ("", "8080")

        self.title("TetherVPN — Мобильный прокси")
        self.configure(fg_color=BG)
        self.minsize(620, 544)
        w, h = 740, min(660, max(544, self.winfo_screenheight() - 112))
        x, y = (self.winfo_screenwidth() - w) // 2, (self.winfo_screenheight() - h) // 2
        self.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
        with Image.open(ICON) as source:
            self.logo = source.convert("RGBA")
        self.iconphoto(True, ImageTk.PhotoImage(self.logo))
        self._build_ui()
        self._sync()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(50, self._dispatch)
        if self.recovery:
            self._note("Остались настройки предыдущего сеанса. Нажмите «Восстановить настройки».", AMBER)
            self.after(200, self._offer_restore)
        else:
            self._intro()
        if not demo:
            threading.Thread(target=self._run_tray, daemon=True).start()

    def _build_ui(self):
        def row(parent, color="transparent"):
            return ctk.CTkFrame(parent, fg_color=color, corner_radius=12)

        def label(parent, text, size=13, color=TEXT, bold=False, **kwargs):
            return ctk.CTkLabel(parent, text=text, text_color=color, height=21,
                                font=(FONT, size, "bold" if bold else "normal"), **kwargs)

        def button(parent, text, command, width, color, hover, height=32, size=12, **kwargs):
            return ctk.CTkButton(parent, text=text, command=command, width=width,
                                 height=height, corner_radius=8, font=(FONT, size, "bold"),
                                 fg_color=color, hover_color=hover, **kwargs)

        body = row(self)
        body.pack(fill="both", expand=True, padx=20, pady=16)
        header = row(body)
        header.pack(fill="x", pady=(0, 14))
        logo = ctk.CTkImage(light_image=self.logo, dark_image=self.logo, size=(36, 36))
        label(header, "", image=logo).pack(side="left", padx=(0, 10))
        label(header, "TetherVPN", 22, bold=True).pack(side="left")
        label(header, "  РЕД ОС  ", 11, MUTED, True, fg_color=LINE, corner_radius=6).pack(
            side="left", padx=10
        )
        self.status = label(header, "", 12, MUTED, True, fg_color=CARD, corner_radius=14)
        self.status.configure(height=30)
        self.status.pack(side="right")
        self.demo_switch = ctk.CTkSwitch(
            header, text="Демо", width=88, switch_width=36, switch_height=20,
            progress_color=PRIMARY, button_color=TEXT, font=(FONT, 13),
            text_color_disabled=AMBER, command=self._toggle_demo
        )
        self.demo_switch.pack(side="right", padx=12)
        if self.demo:
            self.demo_switch.select()

        settings = row(body, CARD)
        settings.pack(fill="x")
        heading = row(settings)
        heading.pack(fill="x", padx=16, pady=(14, 10))
        label(heading, "ПАРАМЕТРЫ ПОДКЛЮЧЕНИЯ", 12, MUTED, True).pack(side="left")
        self.find_btn = button(heading, "Автопоиск прокси", self.autosearch,
                               166, PRIMARY, "#4338CA", text_color="#FFFFFF")
        self.find_btn.pack(side="right")
        fields = row(settings)
        fields.pack(fill="x", padx=16)
        fields.grid_columnconfigure(0, weight=1)
        for i, title in enumerate(("IP-адрес телефона", "Порт", "Диагностика")):
            label(fields, title, 13).grid(row=0, column=i, sticky="w", pady=(0, 5))
        style = dict(fg_color=BG, border_color=LINE, height=40,
                     corner_radius=8, font=(MONO, 15), text_color=TEXT)
        self.ip_entry = ctk.CTkEntry(fields, placeholder_text="192.168.43.1", **style)
        self.ip_entry.grid(row=1, column=0, sticky="ew", padx=(0, 12))
        self.port_entry = ctk.CTkEntry(fields, width=100, **style)
        self.port_entry.grid(row=1, column=1, padx=(0, 12))
        self.port_entry.insert(0, "8080")
        self.test_btn = button(fields, "Проверить", self.check, 140, "#1E293B", "#334155",
                               height=40, size=13, border_width=1, border_color="#39729E",
                               text_color=BLUE)
        self.test_btn.grid(row=1, column=2)
        self.note = label(settings, "", 13, anchor="w", justify="left",
                          fg_color="#1E1F24", corner_radius=8, padx=12, wraplength=505)
        self.note.configure(height=46)
        self.note.pack(fill="x", padx=16, pady=(14, 8))
        self.detail = label(settings, "", 12, MUTED, anchor="w")
        self.detail.pack(fill="x", padx=17, pady=(0, 12))

        actions = row(body)
        actions.pack(fill="x", pady=14)
        actions.grid_columnconfigure((0, 1), weight=1, uniform="buttons")
        self.enable_btn = button(actions, "Включить прокси", self.enable, 200, GREEN,
                                 "#34D399", height=46, size=14, text_color="#05241C")
        self.enable_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.reset_btn = button(actions, "Восстановить настройки", self.reset, 200, RED,
                                "#F87171", height=46, size=14, text_color="#180606")
        self.reset_btn.grid(row=0, column=1, sticky="ew", padx=(6, 0))

        journal = row(body, CARD)
        journal.pack(fill="both", expand=True)
        controls = row(journal)
        controls.pack(fill="x", padx=16, pady=(12, 8))
        label(controls, "ЖУРНАЛ ОПЕРАЦИЙ", 12, MUTED, True).pack(side="left")
        button(controls, "Копировать", self._copy_log, 106, LINE, "#464951", 30).pack(
            side="right", padx=(8, 0)
        )
        button(controls, "Очистить", self._clear_log, 90, LINE, "#464951", 30).pack(side="right")
        self.log_box = ctk.CTkTextbox(journal, height=75, wrap="word", font=(MONO, 13),
                                      fg_color="#141517", text_color=TEXT, corner_radius=8,
                                      border_spacing=10, state="disabled")
        self.log_box.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        for color in (MUTED, GREEN, RED, AMBER, BLUE):
            self.log_box.tag_config(color, foreground=color)

    def _log(self, text, color=MUTED):
        stamp = time.strftime("%H:%M:%S")
        prefix = "Демо · " if self.demo else ""
        self.log_box.configure(state="normal")
        self.log_box.insert("end", f"{stamp}  ", MUTED)
        self.log_box.insert("end", f"{prefix}{text}\n", color)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _copy_log(self):
        self.clipboard_clear()
        self.clipboard_append(self.log_box.get("1.0", "end-1c"))
        self._log("Журнал скопирован.", BLUE)

    def _clear_log(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _note(self, text, color=MUTED):
        self._log(text, color)
        if len(text) > 115 or "\n" in text:
            text = "Сведения об операции приведены в журнале ниже."
        self.note.configure(text=text, text_color=color)

    def _intro(self):
        if self.demo:
            self._note("Нажмите «Автопоиск прокси», затем «Включить прокси».", AMBER)
        else:
            self._note("Включите раздачу в TetherVPN на своём телефоне и введите его адрес.")
            self._log("Автопоиск подставит адрес шлюза. Сверьте его с адресом на телефоне.")
            self._log("Проверка запрашивает у телефона соединение с example.com:443.")

    def _sync(self):
        editable = not (self.busy or self.closing or self.connected or self.recovery)
        restore = not (self.busy or self.closing) and (self.connected or self.recovery)
        for control in (self.ip_entry, self.port_entry, self.find_btn, self.test_btn):
            control.configure(state="normal" if editable else "disabled")
        self.demo_switch.configure(state="normal" if editable and not self.demo_only else "disabled")
        self.enable_btn.configure(state="normal" if editable else "disabled",
                                  fg_color=GREEN if editable else "#1A473E",
                                  text_color_disabled="#89D7BE")
        self.reset_btn.configure(state="normal" if restore else "disabled",
                                 text="Восстановить настройки" if self.recovery else "Отключить прокси",
                                 fg_color=RED if restore else "#512C32",
                                 text_color_disabled="#F3A3A9")
        if self.busy:
            caption, color = "Выполняется…", BLUE
        elif self.recovery:
            caption, color = "Восстановление", AMBER
        elif self.connected:
            caption, color = "Прокси включён", GREEN
        else:
            caption, color = "Отключено", MUTED
        if self.demo:
            caption = "Демо · " + caption
            self.detail.configure(text="Учебный режим. Нет сетевых запросов и изменений настроек.",
                                  text_color=AMBER)
        else:
            self.detail.configure(text=f"{self.manager.desktop()}  ·  Только для программ с поддержкой прокси рабочего стола",
                                  text_color=MUTED)
        self.status.configure(text=f"   ●  {caption}   ", text_color=color)

    def _fill(self, ip, port):
        for entry, value in ((self.ip_entry, ip), (self.port_entry, port)):
            entry.configure(state="normal")
            entry.delete(0, "end")
            entry.insert(0, str(value))

    def _toggle_demo(self):
        self.demo = bool(self.demo_switch.get())
        if self.demo:
            self.saved_fields = (self.ip_entry.get(), self.port_entry.get())
            self._fill("", 8080)
        else:
            self._fill(*self.saved_fields)
        self._intro()
        self._sync()

    def _dispatch(self):
        try:
            while not self.stopped:
                self.events.get_nowait()()
        except queue.Empty:
            self.after(50, self._dispatch)

    def _task(self, description, work, done, resetting=False):
        self.busy = True
        self._note(description, BLUE)
        self._sync()

        def finish(result=None, error=None):
            self.busy = False
            if error is None:
                done(result)
            else:
                if resetting:
                    self.connected = None
                if not self.demo:
                    self.recovery = self.manager.pending()
                self._note(str(error), RED)
            self._sync()
            if self.closing:
                if resetting and error is not None:
                    self.closing = False
                    self._sync()
                    if messagebox.askyesno(
                        "Проверьте настройки прокси",
                        f"Восстановление не завершено.\n\n{error}\n\n"
                        "Выйти и повторить восстановление при следующем запуске?",
                        parent=self, default="no"
                    ):
                        self._quit()
                else:
                    self.close()

        def run():
            try:
                result = work()
            except Exception as exc:
                self.events.put(lambda error=exc: finish(error=error))
            else:
                self.events.put(lambda: finish(result))

        threading.Thread(target=run, daemon=True).start()

    def autosearch(self):
        port = self.port_entry.get().strip() or "8080"

        def found(ip):
            self._fill(ip, port)
            self._note(f"Шлюз {ip}. Перед подключением сверьте адрес с телефоном.", BLUE)

        self._task("Определяем адрес шлюза…",
                   lambda: DEMO_PHONE[0] if self.demo else phone.detect_gateway(), found)

    def check(self):
        self._probe(enable=False)

    def enable(self):
        self._probe(enable=True)

    def _probe(self, enable):
        try:
            target = phone.validate_endpoint(self.ip_entry.get(), self.port_entry.get())
        except (ValueError, RuntimeError) as exc:
            self._note(str(exc), RED)
            return
        address = f"{target[0]}:{target[1]}"
        if enable and not self.demo and not messagebox.askokcancel(
            "Подключение к телефону",
            f"Адрес {address} совпадает с адресом в TetherVPN на вашем телефоне?\n\n"
            "После проверки приложение временно изменит настройки HTTP и HTTPS "
            "прокси вашего рабочего стола. Подключайтесь только в разрешённой сети.",
            parent=self, default="cancel"
        ):
            return

        def work():
            if self.demo:
                time.sleep(0.35)
                if target != DEMO_PHONE:
                    raise RuntimeError("Для демонстрации подставьте адрес кнопкой «Автопоиск прокси» и порт 8080.")
                return 24
            latency = phone.check_proxy(*target)
            if enable:
                self.manager.enable(*target)
            return latency

        def success(ms):
            self._note(f"Проверка пройдена · {address} · {ms:.0f} мс", GREEN)
            if enable:
                self.connected = target
                self._log("Прокси включён. Для отключения нажмите «Отключить прокси».", GREEN)
                if not self.demo:
                    self.after(8000, self._watch, target)

        self._task(f"Проверяем прокси {address}…", work, success)

    def _watch(self, target, misses=0):
        # Object identity distinguishes reconnects to the same endpoint.
        if target is not self.connected or self.busy or self.closing:
            return

        def report(ok):
            if target is not self.connected or self.busy or self.closing:
                return
            if ok and misses:
                self._note("Телефон снова доступен.", GREEN)
            if not ok:
                if misses:
                    self._log("Связь потеряна. Восстанавливаем прежние настройки.", RED)
                    self.reset()
                    return
                self._note("Телефон не отвечает. Повторяем проверку…", AMBER)
            self.after(8000, self._watch, target, 0 if ok else misses + 1)

        def poll():
            try:
                ok = phone.is_reachable(*target)
            except (RuntimeError, OSError, ValueError):
                ok = False
            self.events.put(lambda: report(ok))

        threading.Thread(target=poll, daemon=True).start()

    def _offer_restore(self):
        if self.recovery and not self.busy and messagebox.askyesno(
            "Предыдущий сеанс TetherVPN не завершён",
            "Восстановить сохранённые настройки прокси?", parent=self
        ):
            self.reset()

    def reset(self):
        if self.busy or not (self.recovery or self.connected):
            return

        def restored(_):
            self.connected = None
            self.recovery = False
            self._note("Настройки прокси восстановлены.", GREEN)

        self._task("Восстанавливаем настройки…",
                   (lambda: None) if self.demo else self.manager.reset, restored, resetting=True)

    def _run_tray(self):
        # A desktop can lack a notification area. Never hide the only accessible window.
        try:
            import pystray
            menu = pystray.Menu(
                pystray.MenuItem("Открыть", lambda: self.events.put(self._show), default=True),
                pystray.MenuItem("Отключить и выйти", lambda: self.events.put(self.close))
            )
            self.tray = pystray.Icon("TetherVPN", self.logo, "TetherVPN", menu)
            self.tray.run()
        except Exception:
            self.events.put(lambda: self._log("Трей недоступен. Окно можно свернуть на панель задач."))

    def _show(self):
        self.deiconify()
        self.lift()

    def close(self):
        self.closing = True
        if self.busy:
            self._note("Ждём завершения операции перед выходом…", AMBER)
        elif self.connected:
            self.reset()
        else:
            self._quit()

    def _quit(self):
        self.stopped = True
        if self.tray:
            with suppress(Exception):
                self.tray.stop()
        self.destroy()


def _gui_test(app):
    """Exercise the demo widgets without invoking an actual proxy backend."""
    step = 0
    ok = False
    deadline = time.monotonic() + 20

    def exercise():
        nonlocal step, ok
        if time.monotonic() >= deadline:
            app.destroy()
            return
        app.after(50, exercise)
        if app.busy:
            return
        if step == 0:
            app.find_btn.invoke()
        elif step == 1 and app.ip_entry.get() == DEMO_PHONE[0]:
            app.test_btn.invoke()
        elif step == 2 and "Проверка пройдена" in app.log_box.get("1.0", "end"):
            app.enable_btn.invoke()
        elif step == 3 and app.connected == DEMO_PHONE:
            app.reset_btn.invoke()
        elif step == 4 and app.connected is None:
            ok = "восстановлены" in app.log_box.get("1.0", "end")
            app.close()
        else:
            app.destroy()
        step += 1

    app.after(100, exercise)
    app.mainloop()
    print("GUI OK" if ok else f"GUI FAILED (step {step})")
    return 0 if ok else 1


def main():
    parser = argparse.ArgumentParser(description="TetherVPN для РЕД ОС")
    parser.add_argument("--demo", action="store_true", help="запустить только учебную симуляцию")
    parser.add_argument("--smoke-test", action="store_true", help="проверить сборку без экрана и сети")
    parser.add_argument("--gui-test", action="store_true", help="проверить интерфейс в деморежиме")
    args = parser.parse_args()
    if args.smoke_test:
        with Image.open(ICON) as image:
            image.verify()
        if phone.validate_endpoint(DEMO_PHONE[0], "8080") != DEMO_PHONE:
            raise RuntimeError("Не пройдена проверка адреса телефона.")
        print("TetherVPN OK")
        return 0

    demo = args.demo or args.gui_test
    try:
        with nullcontext() if demo else phone.instance_lock():
            app = TetherVPNApp(demo)
            if args.gui_test:
                return _gui_test(app)
            for signum in (signal.SIGINT, signal.SIGTERM):
                signal.signal(signum, lambda *_: app.events.put(app.close))
            app.mainloop()
            return 0
    except (RuntimeError, OSError, tk.TclError) as exc:
        print(f"TetherVPN: {exc}", file=sys.stderr)
        if not args.gui_test:
            with suppress(tk.TclError):
                messagebox.showerror("TetherVPN", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
