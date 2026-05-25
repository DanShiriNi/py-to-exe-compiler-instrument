import os
import sys
import subprocess
import shutil
import datetime
import winreg as reg
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import traceback
import ctypes


def is_admin() -> bool:
    """Проверка, запущена ли программа от имени администратора."""
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except:
        return False


def run_as_admin():
    try:
        ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, " ".join(sys.argv), None, 1
        )
    except Exception as e:
        messagebox.showerror("Ошибка", f"Не удалось запросить права администратора:\n{e}")
        sys.exit(1)
    sys.exit(0)


def resource_path(relative_path):
    """Возвращает правильный путь к файлу (работает и при разработке, и в собранном .exe)"""
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)


# ==================== ФУНКЦИЯ ПЕРЕНОСА СТРОК ====================
def wrap_text(text, width=65):
    """
    Разбивает длинную строку на части не длиннее `width` символов,
    вставляя переносы \n по словам или разрешённым символам.
    """
    if not isinstance(text, str):
        text = str(text)

    delimiters = set(" ,.;'\":{}[]*/\\|<>?!@#№$%^&()-_=+`~!")

    def split_chunk(chunk):
        if len(chunk) <= width:
            return chunk
        for i in range(width, 0, -1):
            if chunk[i] in delimiters:
                return chunk[:i+1] + "\n" + split_chunk(chunk[i+1:])
        return chunk[:width] + "\n" + split_chunk(chunk[width:])

    lines = text.splitlines()
    wrapped_lines = []
    for line in lines:
        if len(line) <= width:
            wrapped_lines.append(line)
        else:
            wrapped_lines.append(split_chunk(line))
    return "\n".join(wrapped_lines)


icon_path = resource_path("icon.ico")


# ==========================================
# 1. РЕГИСТРАЦИЯ / ПРОВЕРКА / УДАЛЕНИЕ В РЕЕСТРЕ
# ==========================================
def register_context_menu():
    cwd = os.getcwd()
    script_path = os.path.join(cwd, "ExePyler.exe")
    command = f'"{script_path}" "%1"'

    def add_context_menu(key_root, shell_path, menu_text):
        key = reg.CreateKeyEx(key_root, shell_path)
        reg.SetValue(key, '', reg.REG_SZ, menu_text)
        reg.SetValueEx(key, "Icon", 0, reg.REG_SZ, script_path)
        cmd_key = reg.CreateKeyEx(key, "command")
        reg.SetValue(cmd_key, '', reg.REG_SZ, command)

    try:
        add_context_menu(reg.HKEY_CLASSES_ROOT, r"*\shell\ExePyler", "Компилировать &файл с ExePyler")
        return True
    except:
        return False


def unregister_context_menu(
    key_root = reg.HKEY_CLASSES_ROOT,
    subkey_path = r"*\shell\ExePyler"
):
    try:
        key = reg.OpenKey(key_root, subkey_path, 0, reg.KEY_READ | reg.KEY_WRITE)
        i = 0
        while True:
            try:
                subkey_name = reg.EnumKey(key, i)
                unregister_context_menu(key_root, subkey_path + "\\" + subkey_name)
                i += 1
            except OSError:
                break
        reg.CloseKey(key)
        reg.DeleteKey(key_root, subkey_path)
        return True
    except:
        return False


def is_context_menu_registered():
    try:
        key = reg.OpenKey(reg.HKEY_CLASSES_ROOT, r"*\shell\ExePyler", 0, reg.KEY_READ)
        reg.CloseKey(key)
        return True
    except FileNotFoundError:
        return False
    except Exception:
        return False


# ==========================================
# 2. ЛОГИКА СБОРКИ (Фоновый поток)
# ==========================================
def build_process(target_file, q):
    target_file = os.path.abspath(target_file)
    work_dir = os.path.dirname(target_file)
    icon_file = os.path.join(work_dir, "icon.ico")
    base_name = os.path.splitext(os.path.basename(target_file))[0]
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    venv_name = f"{base_name}_{timestamp}"
    venv_dir = os.path.join(work_dir, venv_name)
    venv_python = os.path.join(venv_dir, "Scripts", "python.exe")
    venv_pip = os.path.join(venv_dir, "Scripts", "pip.exe")

    # ---- Вспомогательная функция очистки временных папок ----
    def cleanup_temp_dirs():
        # Удаляем виртуальное окружение
        if os.path.exists(venv_dir):
            try:
                shutil.rmtree(venv_dir)
                q.put(("line", wrap_text(f"Удалена папка виртуального окружения: {venv_dir}")))
            except Exception as e:
                q.put(("line", wrap_text(f"Не удалось удалить {venv_dir}: {e}")))
        # Удаляем папки компиляции (.build, .dist), если они есть
        build_dir = os.path.join(work_dir, f"{base_name}.build")
        dist_dir = os.path.join(work_dir, f"{base_name}.dist")
        for d in [build_dir, dist_dir]:
            if os.path.exists(d):
                try:
                    shutil.rmtree(d)
                    q.put(("line", wrap_text(f"Удалена временная папка: {d}")))
                except Exception as e:
                    q.put(("line", wrap_text(f"Не удалось удалить {d}: {e}")))

    # Этапы
    stages = [
        ("Создание виртуального окружения", ["py", "-3.11", "-m", "venv", venv_dir], 3),
        ("Установка необходимых библиотек", [venv_pip, "install", "-r", "requirements.txt"], 8),
        ("Установка модуля Nuitka", [venv_pip, "install", "nuitka"], 10),
        ("Компиляция кода", [venv_python, "-m", "nuitka", "--onefile",
                             "--windows-console-mode=disable",
                             f"--windows-icon-from-ico={icon_file}",
                             "--enable-plugin=tk-inter",
                             "--include-data-files=icon.ico=icon.ico",
                             "--plugin-disable=anti-bloat",
                             "--remove-output",
                             "--show-progress",
                             "--lto=yes",
                             "--assume-yes-for-downloads",
                             target_file], 95),
        ("Удаление виртуального окружения", None, 100)
    ]

    is_failed = False

    compilation_progress_flags = {15: False, 30: False, 60: False, 85: False}

    for i, (name, cmd, end_prog) in enumerate(stages):
        stage_num = i + 1
        q.put(("status", f"Готово: {stage_num-1} / {len(stages)} | В процессе: {name}"))
        if i == 0:
            q.put(("progress", 0))
        else:
            q.put(("progress", stages[i-1][2]))

        # Последний этап — просто удаляем venv (если он ещё существует)
        if name == "Удаление виртуального окружения":
            cleanup_temp_dirs()
            q.put(("progress", 100))
            continue

        # Блокирующее предупреждение для requirements.txt
        if name == "Установка необходимых библиотек":
            req_file = os.path.join(work_dir, "requirements.txt")
            if not os.path.isfile(req_file):
                wait_event = threading.Event()
                q.put(("warning_blocking", (wait_event,
                       "В папке с проектом не найдено файла с необходимыми сторонними библиотеками.\n\n"
                       "Если проект их использует, следует прописать их в файле \"requirements.txt\" перед продолжением компиляции python-скрипта.")))
                wait_event.wait()
                if not os.path.isfile(req_file):
                    q.put(("line", wrap_text("Предупреждение подтверждено. Пропускаем установку библиотек.")))
                    q.put(("progress", end_prog))
                    continue


        q.put(("line", wrap_text(f"Команда: {' '.join(cmd)}")))
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, bufsize=1, cwd=work_dir, shell=True)
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                q.put(("line", wrap_text(line)))

                if name == "Компиляция кода":
                    if "Generating source code for C backend compiler." in line and not compilation_progress_flags[15]:
                        compilation_progress_flags[15] = True
                        q.put(("progress", 15))
                    elif "Backend C compiler: gcc" in line and not compilation_progress_flags[30]:
                        compilation_progress_flags[30] = True
                        q.put(("progress", 30))
                    elif "(no progress information available for this stage)" in line and not compilation_progress_flags[60]:
                        compilation_progress_flags[60] = True
                        q.put(("progress", 60))
                    elif "Using compression for onefile payload." in line and not compilation_progress_flags[85]:
                        compilation_progress_flags[85] = True
                        q.put(("progress", 85))

            proc.wait()
            if proc.returncode != 0:
                q.put(("line", wrap_text(f"❌ Процесс завершился с кодом {proc.returncode}")))
                q.put(("progress", 95))
                is_failed = True
                cleanup_temp_dirs()   # удаляем всё при ошибке
                q.put(("error", f"Ошибка на этапе '{name}' (код {proc.returncode}). Временные папки удалены."))
                q.put(("done", True))
                return
            else:
                if not (is_failed):
                    q.put(("progress", end_prog))
                    if end_prog == 100:
                        q.put(("line", wrap_text("✅ Успешно завершено.")))
        except Exception as e:
            q.put(("line", wrap_text(f"❌ Исключение: {e}")))
            cleanup_temp_dirs()
            q.put(("error", f"Исключение при выполнении команды '{name}': {e}"))
            q.put(("done", True))
            return

    q.put(("status", f"Готово: {len(stages)} / {len(stages)} | В процессе: Завершено"))
    q.put(("done", True))


# ==========================================
# 3. GUI ИНТЕРФЕЙС (исправлен)
# ==========================================
class ExePylerGUI:
    def __init__(self, target_file):
        self.root = tk.Tk()
        self.root.title("ExePyler Compiler")
        self.root.resizable(False, False)
        self.root.geometry("620x160")
        self.root.iconbitmap(icon_path)
        self.target_file = target_file
        self.q = queue.Queue()
        self.done = False
        self.after_id = None

        self._create_widgets()
        self._center_window()

        self.thread = threading.Thread(target=build_process, args=(target_file, self.q), daemon=True)
        self.thread.start()

        self._poll_queue()
        self.root.mainloop()

    def _create_widgets(self):
        self.status_lbl = tk.Label(self.root, text="Готово: 0 / 5 | В процессе: Подготовка...", font=("Segoe UI", 10))
        self.status_lbl.pack(pady=(12, 4))

        self.progress = ttk.Progressbar(self.root, orient="horizontal", length=580, mode="determinate")
        self.progress.pack(pady=4)

        self.process_lbl = tk.Label(self.root, text="Процесс: Инициализация...", font=("Consolas", 9),
                                    anchor="nw", justify="left", wraplength=580)
        self.process_lbl.pack(pady=4, fill="x", padx=20)

    def _center_window(self):
        self.root.update_idletasks()
        w, h = 620, 160
        x = (self.root.winfo_screenwidth() - w) // 2
        y = (self.root.winfo_screenheight() - h) // 2
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _destroy_window(self):
        if self.root:
            self.root.quit()        # останавливает mainloop
            self.root.update()      # принудительно обрабатывает оставшиеся события
            self.root.destroy()

    def _poll_queue(self):
        if not self.root:
            return

        while not self.q.empty():
            try:
                msg_type, data = self.q.get_nowait()
                if msg_type == "status":
                    self.status_lbl.config(text=data)
                elif msg_type == "progress":
                    self.progress["value"] = data
                elif msg_type == "line":
                    self.process_lbl.config(text=f"Процесс: {data}")
                elif msg_type == "warning_blocking":
                    event, msg = data
                    if self.root.winfo_exists():
                        messagebox.showwarning("Предупреждение", msg)
                    event.set()
                elif msg_type == "warning":
                    if self.root.winfo_exists():
                        messagebox.showwarning("Предупреждение", data)
                elif msg_type == "error":
                    if self.root.winfo_exists():
                        messagebox.showerror("Ошибка компиляции", data)
                elif msg_type == "done":
                    # data = True (успех) или False (ошибка)
                    if self.root.winfo_exists():
                        if data is True:
                            messagebox.showinfo("Завершено", "Компиляция успешно завершена!\nНажмите OK для выхода.")
                        self._destroy_window()
            except queue.Empty:
                break

        if self.root:
            self.root.after(100, self._poll_queue)


# ==========================================
# 4. ТОЧКА ВХОДА
# ==========================================
if __name__ == "__main__":
    # ---- БЛОК ПРОВЕРКИ ПРАВ АДМИНИСТРАТОРА ----
    if not is_admin():
        answer = messagebox.askyesno(
            "Права администратора",
            "Для выполнения операций (регистрация в реестре, компиляция) требуются права администратора.\n\n"
            "Перезапустить программу с правами администратора?\n"
            "(Да – перезапуск, Нет – продолжить без прав)"
        )
        if answer:
            run_as_admin()
        else:
            messagebox.showwarning(
                "Ограниченные права",
                "Программа не сможет нормально работать с ограниченными правами."
            )
            sys.exit()
    # ---- КОНЕЦ БЛОКА ПРОВЕРКИ ----

    try:
        if len(sys.argv) > 1:
            if sys.argv[1] == "--register":
                res = register_context_menu()
                if res is True:
                    messagebox.showinfo("ExePyler", "✅ Контекстное меню успешно зарегистрировано!\nТеперь иконка пункта будет взята из ExePyler.exe.")
                else:
                    messagebox.showerror("ExePyler", f"❌ Ошибка регистрации:\n{res}")
            else:
                target = sys.argv[1].strip('"')
                if os.path.isfile(target) and target.lower().endswith(".py"):
                    ExePylerGUI(target)
                else:
                    messagebox.showerror("ExePyler", "Указан неверный или не существующий .py файл.")
        else:
            root = tk.Tk()
            root.withdraw()
            root.iconbitmap(icon_path)

            if is_context_menu_registered():
                if messagebox.askyesno("ExePyler", "Пункт меню уже зарегистрирован.\nХотите удалить его из контекстного меню?"):
                    res = unregister_context_menu()
                    if res is True:
                        messagebox.showinfo("ExePyler", "Пункт меню успешно удалён!")
                    else:
                        messagebox.showerror("ExePyler", f"❌ Ошибка удаления:\n{res}")
                else:
                    messagebox.showinfo("ExePyler", "Операция отменена. Настройки сохранены.")
            else:
                if messagebox.askyesno("ExePyler", "Зарегистрировать пункт 'Скомпилировать через ExePyler' в контекстном меню для .py файлов?"):
                    res = register_context_menu()
                    if res is True:
                        messagebox.showinfo("ExePyler", "Готово! Теперь кликните ПКМ по .py файлу → пункт появится на верхнем уровне.\nИконка будет взята из ExePyler.exe.")
                    else:
                        messagebox.showerror("ExePyler", f"❌ Ошибка регистрации:\n{res}")
            root.destroy()
    except Exception as e:
        root = tk.Tk()
        root.withdraw()
        root.iconbitmap(icon_path)
        messagebox.showerror("ExePyler Fatal Error", f"Произошла необработанная ошибка:\n{e}\n\n{traceback.format_exc()}")
        root.destroy()