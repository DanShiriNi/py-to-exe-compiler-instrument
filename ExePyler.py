import os
import sys
import subprocess
import shutil
import datetime
import winreg as reg
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import traceback
import ctypes
import tempfile
import ast


# ==========================================
# ГЛОБАЛЬНЫЕ СЛОВАРИ ДЛЯ ПЛАГИНОВ
# ==========================================
PLUGIN_MODULE_MAP = {
    # Стандартные модули
    'tkinter': 'tk-inter',
    'multiprocessing': 'multiprocessing',
    'dill': 'dill-compat',
    'pkg_resources': 'pkg-resources',

    # Научные библиотеки
    'numpy': 'numpy',
    'scipy': 'numpy',          # scipy не имеет отдельного плагина, используем numpy
    'pandas': 'numpy',
    'matplotlib': 'matplotlib', # теперь включается плагин matplotlib
    'xarray': 'numpy',
    'sklearn': 'numpy',
    'skimage': 'numpy',

    # GUI
    'PyQt5': 'pyqt5',
    'PySide2': 'pyside2',
    'PySide6': 'pyside6',

    # Прочие
    'eventlet': 'eventlet',    # плагин eventlet (неофициальный, оставлен)
    'gevent': 'gevent',
    'gi': 'gi',
    'glfw': 'glfw',
    'zmq': 'pyzmq',            # pyzmq – неофициальный, оставлен
    'pyzmq': 'pyzmq',
    'tensorflow': 'tensorflow', # неофициальный, оставлен
    'torch': 'torch',          # оставлен, но теперь с зависимостями (см. ниже)
    'torchvision': 'torch',
    'Pmw': 'pmw-freezer',
    'ethereum': 'ethereum',    # неофициальный, оставлен

    # Новые сопоставления из вашего списка
    'webview': 'pywebview',
    'transformers': 'transformers',
    'spacy': 'spacy',
    'playwright': 'playwright',
    'kivy': 'kivy',
    'pbr': 'pbr-compat',
}

PLUGIN_DEPENDENCIES = {
    'tensorflow': ['numpy'],
    'torch': ['numpy', 'torch-hub', 'torch-jit'],  # при torch автоматически включаем torch-hub и torch-jit
}

# Полный список всех возможных плагинов (из вашего перечня + существующие)
ALL_PLUGINS = sorted(set({
    # Из вашего списка (пакетные + некоторые фичи)
    'delvewheel', 'implicit-imports', 'data-files', 'dll-files',
    'anti-bloat', 'options-nanny', 'pylint-warnings', 'source-inclusion',
    'upx', 'dill-compat', 'gevent', 'gi', 'glfw', 'kivy', 'matplotlib',
    'multiprocessing', 'no-qt', 'pbr-compat', 'pkg-resources', 'playwright',
    'pmw-freezer', 'pywebview', 'spacy', 'tk-inter', 'torch-hub', 'torch-jit',
    'transformers', 'enum-compat', 'pyqt5', 'pyqt6', 'pyside2', 'pyside6',
    # Существовавшие ранее (некоторые могут дублироваться, но set уберёт повторы)
    'numpy', 'torch', 'eventlet', 'pyzmq', 'tensorflow', 'ethereum', 'qt'  # 'qt' можно оставить или убрать
}))


# ==========================================
# ФУНКЦИИ АНАЛИЗА ИМПОРТОВ И ПОЛУЧЕНИЯ ПЛАГИНОВ
# ==========================================
def extract_imports(file_path: str) -> list[str]:
    """Возвращает список имён модулей, импортируемых в указанном Python-файле."""
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            source = f.read()
        tree = ast.parse(source)
    except (SyntaxError, OSError) as e:
        messagebox.showerror("Ошибка", f"Ошибка при чтении или разборе файла:\n{e}")
        return []

    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name.split('.')[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None:
                imports.append(node.module.split('.')[0])
    return sorted(set(imports))


def get_nuitka_plugins(modules: list[str]) -> list[str]:
    """
    Возвращает список плагинов Nuitka с учётом зависимостей между ними.
    """
    plugins = set()
    for module in modules:
        if module in PLUGIN_MODULE_MAP:
            plugins.add(PLUGIN_MODULE_MAP[module])

    to_add = list(plugins)
    while to_add:
        plugin = to_add.pop()
        if plugin in PLUGIN_DEPENDENCIES:
            for dep in PLUGIN_DEPENDENCIES[plugin]:
                if dep not in plugins:
                    plugins.add(dep)
                    to_add.append(dep)

    return sorted(plugins)


# ==========================================
# ФУНКЦИИ РАБОТЫ С АДМИНИСТРИРОВАНИЕМ И РЕЕСТРОМ
# ==========================================
def is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except:
        return False


def run_as_admin():
    try:
        sys_command = " ".join(sys.argv) if len(sys.argv) > 1 else sys.argv[0]
        ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, sys_command, None, 1
        )
    except Exception as e:
        messagebox.showerror("Ошибка", f"Не удалось запросить права администратора:\n{e}")
        sys.exit(1)
    sys.exit(0)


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
    key_root=reg.HKEY_CLASSES_ROOT,
    subkey_path=r"*\shell\ExePyler"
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
# ФУНКЦИЯ ПЕРЕНОСА СТРОК
# ==========================================
def wrap_text(text, width=65):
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


# ==========================================
# ДИАЛОГ НАСТРОЕК
# ==========================================
class SettingsDialog(tk.Toplevel):
    def __init__(self, parent, target_file=None):
        super().__init__(parent)
        self.parent = parent
        self.target_file = target_file
        self.result = None

        self.title("Настройки компиляции")
        self.geometry("700x580")
        self.minsize(600, 500)
        self.iconbitmap(sys.argv[0])
        self.protocol("WM_DELETE_WINDOW", self.on_cancel)

        # Переменные
        self.script_path = tk.StringVar(value=target_file if target_file else "")
        self.output_dir = tk.StringVar(value=os.path.dirname(target_file) if target_file else os.getcwd())
        self.compiler = tk.StringVar(value="nuitka")
        self.one_file = tk.BooleanVar(value=True)
        self.console = tk.BooleanVar(value=True)
        self.icon_path = tk.StringVar()
        self.requirements_path = tk.StringVar()
        self.version = tk.StringVar()
        self.company = tk.StringVar()
        self.open_source = tk.BooleanVar(value=False)
        self.repo_url = tk.StringVar()

        self.additional_vars = [tk.StringVar()]

        # Плагины Nuitka (используем IntVar, как в вашем примере)
        self.plugin_vars = {name: tk.IntVar(value=0) for name in ALL_PLUGINS}

        # Создаём меню
        self._create_menu()

        # Строим интерфейс
        self._build_ui()

        # Привязка отслеживания изменений
        self.script_path.trace('w', self.on_script_changed)
        self.compiler.trace('w', self.on_compiler_changed)

        # Если передан файл, сразу определяем плагины
        if target_file and os.path.isfile(target_file):
            self._auto_detect_plugins()

        self.center_window()
        self.grab_set()
        self.parent.wait_window(self)

    def center_window(self):
        self.update_idletasks()
        w = self.winfo_width()
        h = self.winfo_height()
        x = (self.winfo_screenwidth() - w) // 2
        y = (self.winfo_screenheight() - h) // 2
        self.geometry(f"+{x}+{y}")

    def _create_menu(self):
        menubar = tk.Menu(self)
        self.config(menu=menubar)
        extra_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Доп.функции", menu=extra_menu)
        extra_menu.add_command(label="Зарегистрировать в контекстном меню",
                               command=self.register_context)
        extra_menu.add_command(label="Удалить из контекстного меню",
                               command=self.unregister_context)

    def _build_ui(self):
        # Основной контейнер с прокруткой
        main_container = ttk.Frame(self)
        main_container.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(main_container, highlightthickness=0)
        scrollbar = ttk.Scrollbar(main_container, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.inner_frame = ttk.Frame(self.canvas)
        self.canvas.create_window((0, 0), window=self.inner_frame, anchor='nw')
        self.inner_frame.bind("<Configure>", self._on_frame_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self._bind_mousewheel()

        main_frame = ttk.Frame(self.inner_frame, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # Заголовок
        ttk.Label(main_frame, text="Настройки компиляции ExePyler",
                  font=("Segoe UI", 16, "bold")).grid(row=0, column=0, columnspan=3, pady=(0, 15), sticky="w")

        # --- Расположение скрипта ---
        ttk.Label(main_frame, text="Целевой скрипт:", font=("Segoe UI", 10, "bold")).grid(
            row=1, column=0, sticky="w", pady=(10, 5))
        script_frame = ttk.Frame(main_frame)
        script_frame.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(0, 10))
        script_frame.columnconfigure(0, weight=1)
        ttk.Entry(script_frame, textvariable=self.script_path).grid(row=0, column=0, sticky="ew", padx=(0, 5))
        ttk.Button(script_frame, text="Обзор", command=self.browse_script).grid(row=0, column=1)

        # --- Папка назначения ---
        ttk.Label(main_frame, text="Папка назначения:", font=("Segoe UI", 10, "bold")).grid(
            row=3, column=0, sticky="w", pady=(5, 5))
        output_frame = ttk.Frame(main_frame)
        output_frame.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(0, 10))
        output_frame.columnconfigure(0, weight=1)
        ttk.Entry(output_frame, textvariable=self.output_dir).grid(row=0, column=0, sticky="ew", padx=(0, 5))
        ttk.Button(output_frame, text="Обзор", command=self.browse_output).grid(row=0, column=1)

        ttk.Separator(main_frame, orient='horizontal').grid(row=5, column=0, columnspan=3, sticky="ew", pady=10)

        # --- Настройки ---
        ttk.Label(main_frame, text="Настройки:", font=("Segoe UI", 10, "bold")).grid(
            row=6, column=0, sticky="w", pady=(5, 5))

        # Компилятор
        compiler_frame = ttk.LabelFrame(main_frame, text="Компилятор", padding="5")
        compiler_frame.grid(row=7, column=0, columnspan=3, sticky="ew", pady=5)
        ttk.Radiobutton(compiler_frame, text="Nuitka", variable=self.compiler, value="nuitka").pack(anchor="w")
        ttk.Radiobutton(compiler_frame, text="PyInstaller", variable=self.compiler, value="pyinstaller").pack(anchor="w")

        # Режим упаковки
        mode_frame = ttk.LabelFrame(main_frame, text="Режим упаковки", padding="5")
        mode_frame.grid(row=8, column=0, columnspan=3, sticky="ew", pady=5)
        ttk.Radiobutton(mode_frame, text="Один файл", variable=self.one_file, value=True).pack(anchor="w")
        ttk.Radiobutton(mode_frame, text="Одна папка", variable=self.one_file, value=False).pack(anchor="w")

        # Консоль / Окно
        console_frame = ttk.LabelFrame(main_frame, text="Консоль / Окно", padding="5")
        console_frame.grid(row=9, column=0, columnspan=3, sticky="ew", pady=5)
        ttk.Radiobutton(console_frame, text="С консолью", variable=self.console, value=True).pack(anchor="w")
        ttk.Radiobutton(console_frame, text="Без консоли (окно)", variable=self.console, value=False).pack(anchor="w")

        # Иконка
        icon_frame = ttk.Frame(main_frame)
        icon_frame.grid(row=10, column=0, columnspan=3, sticky="ew", pady=5)
        icon_frame.columnconfigure(0, weight=0)
        icon_frame.columnconfigure(1, weight=1)
        icon_frame.columnconfigure(2, weight=0)
        ttk.Label(icon_frame, text="Иконка (.ico):").grid(row=0, column=0, sticky="w", padx=(0, 10))
        ttk.Entry(icon_frame, textvariable=self.icon_path).grid(row=0, column=1, sticky="ew", padx=(0, 5))
        ttk.Button(icon_frame, text="Обзор", command=self.browse_icon).grid(row=0, column=2)

        # requirements.txt
        req_frame = ttk.Frame(main_frame)
        req_frame.grid(row=11, column=0, columnspan=3, sticky="ew", pady=5)
        req_frame.columnconfigure(0, weight=0)
        req_frame.columnconfigure(1, weight=1)
        req_frame.columnconfigure(2, weight=0)
        ttk.Label(req_frame, text="requirements.txt:").grid(row=0, column=0, sticky="w", padx=(0, 10))
        ttk.Entry(req_frame, textvariable=self.requirements_path).grid(row=0, column=1, sticky="ew", padx=(0, 5))
        ttk.Button(req_frame, text="Обзор", command=self.browse_req).grid(row=0, column=2)

        # Информация о программе
        info_frame = ttk.LabelFrame(main_frame, text="Информация о программе (необязательно)", padding="5")
        info_frame.grid(row=12, column=0, columnspan=3, sticky="ew", pady=5)
        ttk.Label(info_frame, text="Версия:").grid(row=0, column=0, sticky="w", padx=5, pady=2)
        ttk.Entry(info_frame, textvariable=self.version, width=30).grid(row=0, column=1, sticky="w", padx=5, pady=2)
        ttk.Label(info_frame, text="Название компании:").grid(row=1, column=0, sticky="w", padx=5, pady=2)
        ttk.Entry(info_frame, textvariable=self.company, width=30).grid(row=1, column=1, sticky="w", padx=5, pady=2)
        ttk.Checkbutton(info_frame, text="Проект Open-Source", variable=self.open_source).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=5, pady=2)
        ttk.Label(info_frame, text="Ссылка на репозиторий:").grid(row=3, column=0, sticky="w", padx=5, pady=2)
        ttk.Entry(info_frame, textvariable=self.repo_url, width=30).grid(row=3, column=1, sticky="w", padx=5, pady=2)

        # Дополнительные файлы
        add_files_label = ttk.Label(main_frame, text="Дополнительные файлы:", font=("Segoe UI", 10, "bold"))
        add_files_label.grid(row=13, column=0, sticky="w", pady=(10, 5))
        self.add_files_container = ttk.Frame(main_frame)
        self.add_files_container.grid(row=14, column=0, columnspan=3, sticky="ew", pady=5)
        self.add_files_container.columnconfigure(0, weight=1)
        self._update_additional_rows()

        # --- Плагины Nuitka (в отдельном контейнере для скрытия/показа) ---
        self.plugins_container = ttk.Frame(main_frame)
        self.plugins_container.grid(row=15, column=0, columnspan=3, sticky="ew", pady=5)

        plugins_frame = ttk.LabelFrame(self.plugins_container, text="Плагины Nuitka (автоматически + ручные)", padding="5")
        plugins_frame.pack(fill=tk.X, expand=True)

        row_idx, col_idx = 0, 0
        for name in ALL_PLUGINS:
            var = self.plugin_vars[name]
            ttk.Checkbutton(plugins_frame, text=name, variable=var).grid(row=row_idx, column=col_idx, sticky="w", padx=5, pady=2)
            col_idx += 1
            if col_idx > 1:
                col_idx = 0
                row_idx += 1

        # Изначально скрываем, если компилятор не Nuitka
        if self.compiler.get() != 'nuitka':
            self.plugins_container.grid_remove()

        # Кнопки действий
        btn_frame = ttk.Frame(main_frame)
        btn_frame.grid(row=16, column=0, columnspan=3, pady=20)
        ttk.Button(btn_frame, text="Компилировать", command=self.on_compile).pack(side=tk.RIGHT, padx=5)
        ttk.Button(btn_frame, text="Отмена", command=self.on_cancel).pack(side=tk.RIGHT, padx=5)

        main_frame.columnconfigure(0, weight=1)
        main_frame.columnconfigure(1, weight=0)
        main_frame.columnconfigure(2, weight=0)

    # ----- Вспомогательные методы -----
    def _on_frame_configure(self, event):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        self.canvas.itemconfig(1, width=event.width)

    def _bind_mousewheel(self):
        def on_mousewheel(event):
            self.canvas.yview_scroll(int(-1*(event.delta/120)), "units")
        self.canvas.bind_all("<MouseWheel>", on_mousewheel)
        self.canvas.bind_all("<Button-4>", lambda e: self.canvas.yview_scroll(-1, "units"))
        self.canvas.bind_all("<Button-5>", lambda e: self.canvas.yview_scroll(1, "units"))

    def _update_additional_rows(self):
        for child in self.add_files_container.winfo_children():
            child.destroy()
        for idx, var in enumerate(self.additional_vars):
            row_frame = ttk.Frame(self.add_files_container)
            row_frame.pack(fill=tk.X, pady=2)
            row_frame.columnconfigure(0, weight=1)
            ttk.Entry(row_frame, textvariable=var).grid(row=0, column=0, sticky="ew", padx=(0, 5))
            ttk.Button(row_frame, text="Обзор",
                       command=lambda i=idx: self.browse_additional(i)).grid(row=0, column=1, padx=(0, 5))
            if idx != len(self.additional_vars) - 1:
                ttk.Button(row_frame, text="✕", width=3,
                           command=lambda i=idx: self.remove_additional_row(i)).grid(row=0, column=2)

    def browse_additional(self, index):
        filename = filedialog.askopenfilename(title="Выберите дополнительный файл")
        if filename:
            self.additional_vars[index].set(filename)
            if index == len(self.additional_vars) - 1 and filename:
                self.additional_vars.append(tk.StringVar())
                self._update_additional_rows()

    def remove_additional_row(self, index):
        if len(self.additional_vars) <= 1:
            return
        del self.additional_vars[index]
        self._update_additional_rows()

    # ----- Обзор файлов -----
    def browse_script(self):
        filename = filedialog.askopenfilename(
            title="Выберите Python скрипт",
            filetypes=[("Python files", "*.py"), ("All files", "*.*")]
        )
        if filename:
            self.script_path.set(filename)   # триггерит trace → on_script_changed → _auto_detect_plugins
            if not self.output_dir.get().strip() or self.output_dir.get().strip() == os.getcwd():
                self.output_dir.set(os.path.dirname(filename))
            # Явный вызов для надёжности
            self._auto_detect_plugins()

    def browse_output(self):
        dirname = filedialog.askdirectory(title="Выберите папку для сохранения")
        if dirname:
            self.output_dir.set(dirname)

    def browse_icon(self):
        filename = filedialog.askopenfilename(
            title="Выберите иконку",
            filetypes=[("Icon files", "*.ico"), ("All files", "*.*")]
        )
        if filename:
            self.icon_path.set(filename)

    def browse_req(self):
        filename = filedialog.askopenfilename(
            title="Выберите requirements.txt",
            filetypes=[("Text files", "*.txt")]
        )
        if filename:
            self.requirements_path.set(filename)

    # ----- Автоопределение плагинов -----
    def _auto_detect_plugins(self):
        """Анализирует текущий скрипт и устанавливает галочки для соответствующих плагинов."""
        script_path = self.script_path.get().strip()
        if not script_path or not os.path.isfile(script_path):
            # Сбрасываем все галочки
            for var in self.plugin_vars.values():
                var.set(0)
            return
        try:
            modules = extract_imports(script_path)
            plugins = get_nuitka_plugins(modules)
            # Сбрасываем все
            for var in self.plugin_vars.values():
                var.set(0)
            # Устанавливаем найденные
            for plugin in plugins:
                if plugin in self.plugin_vars:
                    self.plugin_vars[plugin].set(1)
        except Exception:
            # В случае ошибки сбрасываем все галочки
            for var in self.plugin_vars.values():
                var.set(0)

    # ----- Обработчики изменений -----
    def on_script_changed(self, *args):
        """Вызывается при изменении пути к скрипту (вручную или через обзор)."""
        self._auto_detect_plugins()

    def on_compiler_changed(self, *args):
        """Показывает или скрывает блок плагинов в зависимости от выбранного компилятора."""
        if self.compiler.get() == 'nuitka':
            self.plugins_container.grid()
        else:
            self.plugins_container.grid_remove()

    # ----- Управление контекстным меню -----
    def register_context(self):
        if not is_admin():
            answer = messagebox.askyesno(
                "Права администратора",
                "Для регистрации в контекстном меню требуются права администратора.\n"
                "Перезапустить программу с правами администратора и выполнить регистрацию?"
            )
            if answer:
                sys.argv.append("--register")
                run_as_admin()
            return
        success = register_context_menu()
        if success:
            messagebox.showinfo("Успех", "Контекстное меню успешно зарегистрировано!")
        else:
            messagebox.showerror("Ошибка", "Не удалось зарегистрировать контекстное меню.")

    def unregister_context(self):
        if not is_admin():
            answer = messagebox.askyesno(
                "Права администратора",
                "Для удаления из контекстного меню требуются права администратора.\n"
                "Перезапустить программу с правами администратора и выполнить удаление?"
            )
            if answer:
                sys.argv.append("--unregister")
                run_as_admin()
            return
        success = unregister_context_menu()
        if success:
            messagebox.showinfo("Успех", "Контекстное меню успешно удалено!")
        else:
            messagebox.showerror("Ошибка", "Не удалось удалить контекстное меню.")

    # ----- Компиляция -----
    def on_compile(self):
        if not self.script_path.get().strip():
            messagebox.showerror("Ошибка", "Выберите Python скрипт.")
            return

        def empty_to_none(s):
            s = s.strip()
            return s if s else None

        additional_files = [v.get().strip() for v in self.additional_vars if v.get().strip()]

        config = {
            'compiler': self.compiler.get(),
            'mode': 'onefile' if self.one_file.get() else 'onedir',
            'console': self.console.get(),
            'output_dir': self.output_dir.get().strip() or os.path.dirname(self.script_path.get()),

            'use_icon': bool(self.icon_path.get().strip()),
            'icon_path': empty_to_none(self.icon_path.get()),

            'requirements_path': empty_to_none(self.requirements_path.get()),

            'version': empty_to_none(self.version.get()),
            'company': empty_to_none(self.company.get()),
            'is_open_source': self.open_source.get(),
            'repo_url': empty_to_none(self.repo_url.get()),

            'additional_files': additional_files,
            'manual_plugins': [name for name, var in self.plugin_vars.items() if var.get() == 1],
        }

        # Для Nuitka используем отмеченные плагины
        if config['compiler'] == 'nuitka':
            config['plugins'] = [name for name, var in self.plugin_vars.items() if var.get() == 1]
        else:
            config['plugins'] = []

        self.result = config
        self.destroy()

    def on_cancel(self):
        self.result = None
        self.destroy()


# ==========================================
# ЛОГИКА СБОРКИ
# ==========================================
def build_process(target_file, config, q):
    target_file = os.path.abspath(target_file)
    work_dir = os.path.dirname(target_file)
    output_dir = config.get('output_dir', work_dir)
    base_name = os.path.splitext(os.path.basename(target_file))[0]
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    venv_name = f"{base_name}_{timestamp}"
    venv_dir = os.path.join(work_dir, venv_name)
    venv_python = os.path.join(venv_dir, "Scripts", "python.exe")
    venv_pip = os.path.join(venv_dir, "Scripts", "pip.exe")

    icon_file = config['icon_path'] if config.get('use_icon') else None
    req_file = config.get('requirements_path')
    version = config.get('version')
    company = config.get('company')
    console_mode = config.get('console', True)
    additional_files = config.get('additional_files', [])

    # Копирайт
    if config.get('is_open_source') and config.get('repo_url'):
        copyright_text = f"Copyright ©{datetime.datetime.now().year} {company}. Open-source project: {config['repo_url']}"
    elif company:
        copyright_text = f"Copyright ©{datetime.datetime.now().year} {company}."
    else:
        copyright_text = None

    log_lines = []

    def log_line(line):
        log_lines.append(line)
        q.put(("line", wrap_text(line)))

    def cleanup_temp_dirs():
        if os.path.exists(venv_dir):
            try:
                shutil.rmtree(venv_dir)
                log_line(f"Удалена папка виртуального окружения: {venv_dir}")
            except Exception as e:
                log_line(f"Не удалось удалить {venv_dir}: {e}")
        for d in [os.path.join(work_dir, f"{base_name}.build"), os.path.join(work_dir, "build")]:
            if os.path.exists(d):
                try:
                    shutil.rmtree(d)
                    log_line(f"Удалена временная папка: {d}")
                except Exception as e:
                    log_line(f"Не удалось удалить {d}: {e}")
        for d in [os.path.join(work_dir, f"{base_name}.dist"), os.path.join(work_dir, "dist")]:
            if os.path.exists(d):
                try:
                    shutil.rmtree(d)
                    log_line(f"Удалена временная папка: {d}")
                except Exception as e:
                    log_line(f"Не удалось удалить {d}: {e}")
        spec_file = os.path.join(work_dir, f"{base_name}.spec")
        if os.path.exists(spec_file):
            try:
                os.remove(spec_file)
                log_line(f"Удалён файл спецификации: {spec_file}")
            except Exception as e:
                log_line(f"Не удалось удалить {spec_file}: {e}")

    def create_pyinstaller_version_file():
        if not version and not company and not copyright_text:
            return None
        copyright_for_pyinstaller = copyright_text.replace("©", "(C) ") if copyright_text else ""
        vf = tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False, encoding='utf-8')
        vf.write(f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({version.replace('.', ',') if version else '1,0,0,0'}),
    prodvers=({version.replace('.', ',') if version else '1,0,0,0'}),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
    ),
  kids=[
    StringFileInfo(
      [
      StringTable(
        u'040904B0',
        [StringStruct(u'CompanyName', u'{company}'),
        StringStruct(u'FileDescription', u'{base_name}'),
        StringStruct(u'FileVersion', u'{version}'),
        StringStruct(u'InternalName', u'{base_name}'),
        StringStruct(u'LegalCopyright', u'{copyright_for_pyinstaller}'),
        StringStruct(u'OriginalFilename', u'{base_name}.exe'),
        StringStruct(u'ProductName', u'{base_name}'),
        StringStruct(u'ProductVersion', u'{version}')])
      ]),
    VarFileInfo([VarStruct(u'Translation', [1033, 1200])])
  ]
)
""".format(version=version, company=company, base_name=base_name, copyright_for_pyinstaller=copyright_for_pyinstaller))
        vf.close()
        return vf.name

    stages = []
    stages.append(("Создание виртуального окружения", ["py", "-3.11", "-m", "venv", venv_dir], 3))

    if req_file and os.path.isfile(req_file):
        stages.append(("Установка библиотек из requirements.txt", [venv_pip, "install", "-r", req_file], 8))
    else:
        stages.append(("Проверка requirements.txt (пропущено)", None, 8))

    if config['compiler'] == 'nuitka':
        stages.append(("Установка Nuitka", [venv_pip, "install", "nuitka"], 10))
    else:
        stages.append(("Установка PyInstaller", [venv_pip, "install", "pyinstaller"], 10))

    compiler_name = config['compiler']
    mode = config['mode']

    if compiler_name == 'nuitka':
        cmd = [venv_python, "-m", "nuitka"]
        if mode == 'onefile':
            cmd.append("--mode=onefile")
        else:
            cmd.append("--mode=onedir")
        if console_mode:
            cmd.append("--windows-console-mode=attach")
        else:
            cmd.append("--windows-console-mode=disable")
        if icon_file and os.path.isfile(icon_file):
            cmd.append(f"--windows-icon-from-ico={icon_file}")
        for plugin in config.get('plugins', []):
            cmd.append(f"--enable-plugin={plugin}")
        cmd.append("--follow-imports")
        cmd.append("--plugin-disable=anti-bloat")
        cmd.append("--remove-output")
        cmd.append("--show-progress")
        cmd.append("--lto=yes")
        cmd.append("--assume-yes-for-downloads")
        if version:
            cmd.append(f"--file-version={version}")
            cmd.append(f"--product-version={version}")
        else:
            cmd.append("--file-version=0.0.0.0")
            cmd.append("--product-version=0.0.0.0")
        if company:
            cmd.append(f"--windows-company-name=\"{company}\"")
        if copyright_text:
            cmd.append(f"--copyright=\"{copyright_text}\"")
        cmd.append(f"--file-description=\"{base_name}\"")
        cmd.append(f"--product-name=\"{base_name}\"")
        if output_dir:
            cmd.append(f"--output-dir={output_dir}")
        for file_path in additional_files:
            if os.path.isfile(file_path):
                dest_name = os.path.basename(file_path)
                cmd.append(f"--include-data-file={file_path}={dest_name}")
        cmd.append(target_file)
        stages.append(("Компиляция (Nuitka)", cmd, 95))
    else:
        cmd = [venv_python, "-m", "PyInstaller"]
        if mode == 'onefile':
            cmd.append("--onefile")
        else:
            cmd.append("--onedir")
        if not console_mode:
            cmd.append("--noconsole")
        if icon_file and os.path.isfile(icon_file):
            cmd.append(f"--icon={icon_file}")
        version_file = create_pyinstaller_version_file()
        if version_file:
            cmd.append(f"--version-file={version_file}")
        if output_dir:
            cmd.append(f"--distpath={output_dir}")
            cmd.append("--workpath=" + os.path.join(work_dir, "build"))
        else:
            cmd.append("--distpath=.")
        cmd.append("--noconfirm")
        for file_path in additional_files:
            if os.path.isfile(file_path):
                dest_name = os.path.basename(file_path)
                cmd.append(f"--add-data={file_path};{dest_name}")
        cmd.append(target_file)
        stages.append(("Компиляция (PyInstaller)", cmd, 95))

    stages.append(("Очистка временных файлов", None, 100))

    is_failed = False
    compilation_progress_flags = {15: False, 30: False, 60: False, 85: False}

    for i, (name, cmd, end_prog) in enumerate(stages):
        stage_num = i + 1
        q.put(("status", f"Готово: {stage_num-1} / {len(stages)} | В процессе: {name}"))
        if i == 0:
            q.put(("progress", 0))
        else:
            q.put(("progress", stages[i-1][2]))

        if name == "Очистка временных файлов":
            cleanup_temp_dirs()
            q.put(("progress", 100))
            continue

        if cmd is None:
            q.put(("progress", end_prog))
            continue

        log_line(f"--- Этап: {name} ---")
        log_line(f"Команда: {' '.join(cmd)}")

        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, bufsize=1, cwd=work_dir, shell=True)
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                log_line(line)

                if config['compiler'] == 'nuitka' and name.startswith("Компиляция"):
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
                log_file_path = os.path.join(work_dir, "compile.log")
                with open(log_file_path, 'w', encoding='utf-8') as f:
                    f.write(f"Ошибка компиляции\n")
                    f.write(f"Время: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                    f.write(f"Целевой файл: {target_file}\n")
                    f.write(f"Этап: {name}\n")
                    f.write(f"Код возврата: {proc.returncode}\n")
                    f.write("="*60 + "\n")
                    f.write("\n".join(log_lines))
                    f.write("\n" + "="*60 + "\n")
                    f.write("Конец лога.\n")
                log_line(f"❌ Лог ошибки сохранён в {log_file_path}")

                log_line(f"❌ Процесс завершился с кодом {proc.returncode}")
                q.put(("progress", 95))
                is_failed = True
                cleanup_temp_dirs()
                q.put(("error", f"Ошибка на этапе '{name}' (код {proc.returncode}). Временные папки удалены. Лог: {log_file_path}"))
                q.put(("done", True))
                return
            else:
                if not is_failed:
                    q.put(("progress", end_prog))
                    if end_prog == 100:
                        log_line("✅ Успешно завершено.")
        except Exception as e:
            log_file_path = os.path.join(work_dir, "compile.log")
            with open(log_file_path, 'w', encoding='utf-8') as f:
                f.write(f"Исключение при компиляции\n")
                f.write(f"Время: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(f"Целевой файл: {target_file}\n")
                f.write(f"Этап: {name}\n")
                f.write(f"Ошибка: {e}\n")
                f.write("="*60 + "\n")
                f.write("\n".join(log_lines))
                f.write("\n" + "="*60 + "\n")
                f.write("Конец лога.\n")
            log_line(f"❌ Лог исключения сохранён в {log_file_path}")
            log_line(f"❌ Исключение: {e}")
            cleanup_temp_dirs()
            q.put(("error", f"Исключение при выполнении команды '{name}': {e}\nЛог: {log_file_path}"))
            q.put(("done", True))
            return

    q.put(("status", f"Готово: {len(stages)} / {len(stages)} | В процессе: Завершено"))
    q.put(("done", True))


# ==========================================
# GUI КОМПИЛЯЦИИ
# ==========================================
class ExePylerGUI:
    def __init__(self, target_file, config):
        self.root = tk.Tk()
        self.root.title("ExePyler Compiler")
        self.root.resizable(False, False)
        self.root.geometry("620x160")
        self.root.iconbitmap(sys.argv[0])
        self.target_file = target_file
        self.config = config
        self.q = queue.Queue()
        self.done = False
        self.after_id = None

        self._create_widgets()
        self._center_window()

        self.thread = threading.Thread(target=build_process, args=(target_file, config, self.q), daemon=True)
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
            self.root.quit()
            self.root.update()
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
                    if self.root.winfo_exists():
                        if data is True:
                            messagebox.showinfo("Завершено", "Компиляция успешно завершена!\nНажмите OK для выхода.")
                        self._destroy_window()
            except queue.Empty:
                break

        if self.root:
            self.root.after(100, self._poll_queue)


# ==========================================
# ТОЧКА ВХОДА
# ==========================================
if __name__ == "__main__":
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
                "Программа будет работать с ограниченными правами.\n"
                "Некоторые функции (регистрация в контекстном меню) могут быть недоступны."
            )

    try:
        if len(sys.argv) > 1:
            arg = sys.argv[1]
            if arg == "--register":
                if not is_admin():
                    run_as_admin()
                else:
                    res = register_context_menu()
                    if res:
                        messagebox.showinfo("ExePyler", "✅ Контекстное меню успешно зарегистрировано!")
                    else:
                        messagebox.showerror("ExePyler", "❌ Ошибка регистрации контекстного меню.")
                sys.exit(0)
            elif arg == "--unregister":
                if not is_admin():
                    run_as_admin()
                else:
                    res = unregister_context_menu()
                    if res:
                        messagebox.showinfo("ExePyler", "✅ Контекстное меню успешно удалено!")
                    else:
                        messagebox.showerror("ExePyler", "❌ Ошибка удаления контекстного меню.")
                sys.exit(0)
            else:
                target = arg.strip('"')
                if os.path.isfile(target) and target.lower().endswith(".py"):
                    root = tk.Tk()
                    root.withdraw()
                    root.iconbitmap(sys.argv[0])
                    settings = SettingsDialog(root, target)
                    if settings.result is None:
                        root.destroy()
                        sys.exit(0)
                    else:
                        root.destroy()
                        ExePylerGUI(target, settings.result)
                else:
                    messagebox.showerror("ExePyler", "Указан неверный или не существующий .py файл.")
        else:
            root = tk.Tk()
            root.withdraw()
            root.iconbitmap(sys.argv[0])
            settings = SettingsDialog(root)
            if settings.result is None:
                root.destroy()
                sys.exit(0)
            else:
                root.destroy()
                target = settings.script_path.get().strip()
                if os.path.isfile(target) and target.lower().endswith(".py"):
                    ExePylerGUI(target, settings.result)
                else:
                    messagebox.showerror("ExePyler", "Указан неверный или не существующий .py файл.")
                    sys.exit(1)
    except Exception as e:
        root = tk.Tk()
        root.withdraw()
        root.iconbitmap(sys.argv[0])
        messagebox.showerror("ExePyler Fatal Error", f"Произошла необработанная ошибка:\n{e}\n\n{traceback.format_exc()}")
        root.destroy()