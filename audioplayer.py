# =============================================================================
# loud.py — аудио-плеер на PyQt5 + pygame
# =============================================================================
# Импорты разделены по назначению:
import sys, os, json, random                # Системные утилиты, работа с файлами/данными
from typing import Dict, List
from dataclasses import dataclass, asdict, field  # Удобные структуры данных для треков и плейлистов
from PyQt5 import QtGui, QtWidgets          # Основные виджеты и графика PyQt5
from PyQt5.QtCore import Qt, QTimer         # Константы интерфейса и таймер обновления позиции
from PyQt5.QtWidgets import (QApplication, QMainWindow, QFileDialog, QTableWidgetItem, QMessageBox, QInputDialog, QAbstractItemView, QHeaderView, QMenu)
import pygame                               # Фоновый аудио-движок (воспроизведение, громкость, пауза)
from mutagen import File as MutagenFile     # Универсальный парсер аудио-файлов
from mutagen.easyid3 import EasyID3         # Упрощённый доступ к ID3-тегам MP3
from mutagen.id3 import ID3, APIC           # Прямой доступ к ID3 для извлечения обложки (APIC)

LIBRARY_FILE = "library.json"               # Имя файла для сохранения библиотеки

# =============================================================================
# МОДЕЛИ ДАННЫХ
# =============================================================================
@dataclass
class Track:
    file_path: str      # Полный путь к файлу на диске
    title: str          # Название трека
    artist: str         # Исполнитель
    album: str          # Название альбома
    genre: str          # Жанр
    duration: float     # Длительность в секундах

    @staticmethod
    def from_file(p: str) -> "Track":
        # По умолчанию берём имя файла без расширения и ставим заглушки
        t, a, al, g, d = os.path.splitext(os.path.basename(p))[0], "Неизвестный исполнитель", "Неизвестный альбом", "Неизвестный жанр", 0.0
        try:
            audio = MutagenFile(p, easy=True)  # Открываем файл в лёгком режиме
            if audio:
                d = float(audio.info.length or 0.0)  # Извлекаем длительность
                if isinstance(audio, EasyID3):       # Если это MP3 с ID3-тегами
                    # zip сопоставляет ключи тегов со значениями по умолчанию
                    # audio.get(k, [v])[0] возвращает тег или заглушку, если тега нет
                    t, a, al, g = (audio.get(k, [v])[0] for k, v in zip(["title", "artist", "album", "genre"], [t, a, al, g]))
        except: pass  # В случае ошибки оставляем дефолты
        return Track(p, t, a, al, g, d)

@dataclass
class Playlist:
    name: str
    tracks: List[str] = field(default_factory=list)  # Хранит пути к трекам, а не объекты Track, чтобы избежать дублирования данных и упростить сохранение/загрузку

# =============================================================================
# ГЛАВНОЕ ОКНО ПРИЛОЖЕНИЯ
# =============================================================================
class AudioPlayer(QMainWindow):
    def __init__(self):
        super().__init__()
        # Базовые настройки окна
        self.setWindowTitle("loud."); self.resize(1250, 850); self.setMinimumSize(900, 700)

        pygame.mixer.init()  # Запуск аудио-двига до создания виджетов

        # Состояние приложения
        self.tracks: Dict[str, Track] = {}          # Путь -> Объект Track
        self.playlists: Dict[str, Playlist] = {}    # Имя плейлиста -> Объект Playlist
        self.current_playlist_name = self.current_track_path = ""   # Имя текущего плейлиста и трека

        self.is_paused = self.dark_theme = True     # Тема по умолчанию: тёмная
        self._virtual_pos = 0.0; self.slider_dragging = False  # Позиция воспроизведения и флаг перетаскивания слайдера
        self.sort_field, self.sort_ascending = "title", True  # Поле сортировки и направление

        self.header_labels = ["Название", "Исполнитель", "Альбом", "Жанр"]  # Тексты заголовков таблицы
        self._init_ui(); self.apply_theme()  # Строим интерфейс и применяем стили

        # Таймер обновления прогресс-бара (200мс = 5 раз в секунду)
        self.pos_timer = QTimer(self); self.pos_timer.setInterval(200); self.pos_timer.timeout.connect(self.update_position)
        self.load_library()  # Загружаем сохранённые данные при старте

    def _init_ui(self):
        self.stack = QtWidgets.QStackedWidget(); self.setCentralWidget(self.stack)
        # Функция для быстрого создания кнопок с привязкой события
        def btn(txt, c=None): b = QtWidgets.QPushButton(txt); c and b.clicked.connect(c); return b

        # === ЭКРАН 1: БИБЛИОТЕКА ===
        self.lib = QtWidgets.QWidget(); L = QtWidgets.QVBoxLayout(self.lib)
        self.logo = QtWidgets.QLabel("loud."); self.logo.setAlignment(Qt.AlignCenter); self.logo.setStyleSheet("font-size:48px;font-weight:700;margin:20px;")
        L.addWidget(self.logo)

        # Верхняя панель кнопок
        tb = QtWidgets.QHBoxLayout()
        for t, f in [("Добавить", self.add_tracks), ("Плейлист", self.create_playlist), ("Удалить трек", self.delete_selected_track), ("▶ Сейчас играет", self.return_to_player)]: tb.addWidget(btn(t, f))
        tb.addStretch(); tb.addWidget(btn("Тема", self.toggle_theme)); L.addLayout(tb)

        # Центральная часть: список плейлистов + таблица треков
        cl = QtWidgets.QHBoxLayout()
        self.pl_list = QtWidgets.QListWidget()
        self.pl_list.currentItemChanged.connect(self.on_pl_changed) # Срабатывает при выборе плейлиста в списке слева
        self.pl_list.setContextMenuPolicy(Qt.CustomContextMenu)  # Включаем ПКМ для плейлистов
        self.pl_list.customContextMenuRequested.connect(self.on_pl_context)

        self.tbl = QtWidgets.QTableWidget(0, 4)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)  # Выделяем строку целиком
        self.tbl.setSelectionMode(QAbstractItemView.ExtendedSelection) # Разрешаем Ctrl/Shift для мульти-выбора
        self.tbl.setContextMenuPolicy(Qt.CustomContextMenu)            # Включаем ПКМ для треков
        self.tbl.customContextMenuRequested.connect(self.on_track_context_menu)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers); self.tbl.verticalHeader().hide()    # Запрет на редактирование и скрываем нумерацию строк

        # Заголовки столбцов
        for i, t in enumerate(self.header_labels): self.tbl.setHorizontalHeaderItem(i, QTableWidgetItem(t))
        # Настройка ширины колонок: 1-я растягивается, остальные по содержимому
        h = self.tbl.horizontalHeader(); h.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in range(1,4): h.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        h.sectionClicked.connect(self.on_header_click)  # Клик по заголовку = сортировка
        self.tbl.doubleClicked.connect(self.open_now_playing)  # Двойной клик = открыть плеер
        # Определяем Enter для открытия плеера
        self.tbl.keyPressEvent = lambda e: self.open_now_playing() if e.key() in (Qt.Key_Return, Qt.Key_Enter) else QtWidgets.QTableWidget.keyPressEvent(self.tbl, e)
        cl.addWidget(self.pl_list, 2); cl.addWidget(self.tbl, 8); L.addLayout(cl)   # фреймы для треков и плейлистов (20% на 80%)

        # === ЭКРАН 2: ПЛЕЕР ===
        self.ply = QtWidgets.QWidget(); pl = QtWidgets.QVBoxLayout(self.ply)
        tp = QtWidgets.QHBoxLayout()
        bb = btn("◎", lambda: self.stack.setCurrentWidget(self.lib)); bb.setFixedSize(60,60)
        bt = btn("Тема", self.toggle_theme); bt.setMinimumHeight(55)
        tp.addWidget(bb); tp.addStretch(); tp.addWidget(bt); pl.addLayout(tp)

        # Обложка альбома
        self.cover = QtWidgets.QLabel(); self.cover.setMinimumSize(320,320); self.cover.setMaximumSize(500,500); self.cover.setAlignment(Qt.AlignCenter)
        pl.addWidget(self.cover, alignment=Qt.AlignCenter)
        # Названия трека и исполнителя
        self.lbl_t = QtWidgets.QLabel(); self.lbl_t.setAlignment(Qt.AlignCenter); self.lbl_t.setStyleSheet("font-size:28px;font-weight:600;")
        self.lbl_a = QtWidgets.QLabel(); self.lbl_a.setAlignment(Qt.AlignCenter); self.lbl_a.setStyleSheet("font-size:18px;opacity:0.7;")
        pl.addWidget(self.lbl_t); pl.addWidget(self.lbl_a)

        # Слайдер прогресса
        self.pos_sl = QtWidgets.QSlider(Qt.Horizontal)
        self.pos_sl.sliderPressed.connect(lambda: setattr(self, 'slider_dragging', True))
        self.pos_sl.sliderReleased.connect(lambda: setattr(self, 'slider_dragging', False) or self.seek_position())
        self.pos_sl.sliderMoved.connect(self.on_sl_moved)   # Двигаем слайдер — обновляем время, но не меняем позицию воспроизведения, пока не отпустим
        tr = QtWidgets.QHBoxLayout(); tr.addStretch(); tr.addWidget(self.pos_sl); tr.addStretch(); pl.addLayout(tr)
        self.lbl_time = QtWidgets.QLabel("00:00 / 00:00"); self.lbl_time.setAlignment(Qt.AlignCenter); pl.addWidget(self.lbl_time)

        # Кнопки управления
        ct = QtWidgets.QHBoxLayout()
        self.b_prev, self.b_play, self.b_next = (btn("⏮", self.play_prev), btn("▶", self.play_pause), btn("⏭", self.play_next))
        self.b_prev.setFixedSize(110,110); self.b_play.setFixedSize(120,120); self.b_next.setFixedSize(110,110)
        ct.addStretch(); [ct.addWidget(b) for b in (self.b_prev, self.b_play, self.b_next)]; ct.addStretch(); pl.addLayout(ct)

        # Режимы воспроизведения
        self.mode = QtWidgets.QComboBox(); self.mode.addItems(["Обычный режим", "Повтор трека", "Случайный порядок"])
        mw = QtWidgets.QHBoxLayout(); mw.addStretch(); mw.addWidget(self.mode); mw.addStretch(); pl.addLayout(mw)

        # Громкость
        self.vol = QtWidgets.QSlider(Qt.Horizontal); self.vol.setRange(0,100); self.vol.setValue(70); self.vol.valueChanged.connect(self.change_volume)
        vw = QtWidgets.QHBoxLayout(); vw.addStretch(); vw.addWidget(self.vol); vw.addStretch(); pl.addLayout(vw)

        self.stack.addWidget(self.lib); self.stack.addWidget(self.ply); self.stack.setCurrentWidget(self.lib)   # Стек (сохранение состояние экрана) экранов: по умолчанию показываем библиотеку
        self.setFocusPolicy(Qt.StrongFocus)  # Окно ловит нажатия клавиш сразу после запуска

    # =============================================================================
    # ТЕМА ОФОРМЛЕНИЯ
    # =============================================================================
    def _theme_qss(self):
        # Цвета: (фон окна, текст, кнопка, кнопка при наведении, кнопка нажатая, текст нажатой кнопки, список/таблица, заголовок таблицы, слайдер-фон, слайдер-заполнение, ползунок, поле ввода)
        c = ("#111111","white","#1e1e1e","#2a2a2a","white","black","#181818","#202020","#2b2b2b","white","white","#1c1c1c") if self.dark_theme else ("#f5f5f5","black","white","#eaeaea","black","white","white","#efefef","#d0d0d0","black","black","white")
        bg,fg,btn,bho,bpr,fpr,lst,hdr,sgr,ssub,shan,led = c
        # F-строка подставляет цвета в стандартные селекторы Qt
        return f"QMainWindow,QWidget{{background:{bg};color:{fg};font-size:14px}} QPushButton{{background:{btn};border:none;border-radius:24px;padding:14px;font-size:18px;color:{fg}}} QPushButton:hover{{background:{bho}}} QPushButton:pressed{{background:{bpr};color:{fpr}}} QListWidget,QTableWidget,QComboBox{{background:{lst};border:none;border-radius:18px;padding:8px}} QHeaderView::section{{background:{hdr};border:none;padding:10px;border-radius:8px;margin:2px}} QSlider::groove:horizontal{{height:8px;background:{sgr};border-radius:4px}} QSlider::sub-page:horizontal{{background:{ssub};border-radius:4px}} QSlider::add-page:horizontal{{background:{sgr};border-radius:4px}} QSlider::handle:horizontal{{background:{shan};width:18px;margin:-6px 0;border-radius:9px}} QLineEdit{{background:{led};color:{fg};border:none;border-radius:12px;padding:10px}}"

    def apply_theme(self):  # Премименяет тему оформления: обновляет стили и перерисовывает обложку
        self.setStyleSheet(self._theme_qss())  # Применяем стили к окну
        # Если трек не играет — рисуем заглушку, иначе обновляем обложку под текущую тему
        self.reset_cover() if not self.current_track_path else self.update_cover(self.current_track_path)

    def toggle_theme(self): self.dark_theme = not self.dark_theme; self.apply_theme()   # Свитчер темы

    def reset_cover(self):
        p = QtGui.QPixmap(320,320); p.fill(QtGui.QColor("#111111" if self.dark_theme else "#ffffff"))   # Рисуем заглушку в цвет выбранной темы
        self.cover.setPixmap(p)

    # =============================================================================
    # СОХРАНЕНИЕ/ЗАГРУЗКА БИБЛИОТЕКИ (JSON)
    # =============================================================================
    def load_library(self):
        if not os.path.exists(LIBRARY_FILE):
            self.playlists["Библиотека"] = Playlist("Библиотека"); self.current_playlist_name = "Библиотека"; self.refresh_pl(); return
        try:
            with open(LIBRARY_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            # Восстанавливаем объекты Track из словарей
            self.tracks.update({p: Track(**v) for p, v in d.get("tracks", {}).items()})
            # Восстанавливаем объекты Playlist
            self.playlists.update({n: Playlist(**v) for n, v in d.get("playlists", {}).items()})
        except: self.playlists["Библиотека"] = Playlist("Библиотека")
        self.current_playlist_name = list(self.playlists.keys())[0]; self.refresh_pl()

    def save_library(self):
        with open(LIBRARY_FILE, "w", encoding="utf-8") as f:
            json.dump({"tracks": {p: asdict(t) for p, t in self.tracks.items()}, "playlists": {n: asdict(pl) for n, pl in self.playlists.items()}}, f, ensure_ascii=False, indent=2)    # Отключаем асски для читаемости и добавляем отступы

    # =============================================================================
    # ОБНОВЛЕНИЕ ИНТЕРФЕЙСА
    # =============================================================================
    def refresh_pl(self):
        self.pl_list.clear()
        for n in self.playlists: i = QtWidgets.QListWidgetItem(n); i.setData(Qt.UserRole, n); self.pl_list.addItem(i)   # Сохраняем имя в UserRole для удобного доступа
        self.refresh_table()

    def on_pl_changed(self, cur, _):    # cur — текущий выбранный элемент, _ — предыдущий (не используется)
        self.current_playlist_name = cur.data(Qt.UserRole) if cur else ""; self.refresh_table()     # Получаем имя плейлиста из UserRole и обновляем таблицу треков

    def on_pl_context(self, pos):
        item = self.pl_list.itemAt(pos)     # Получаем элемент списка по позиции клика
        if not item: return
        name = item.data(Qt.UserRole)   # Получаем имя плейлиста из UserRole
        if name == "Библиотека": QMessageBox.information(self, "", "Базовый плейлист удалить нельзя."); return
        menu = QtWidgets.QMenu(self); act = menu.addAction(f"Удалить «{name}»")
        if menu.exec_(self.pl_list.mapToGlobal(pos)) == act:    # mapToGlobal преобразует координаты виджета в глобальные координаты экрана
            if QMessageBox.question(self, "", f"Удалить «{name}»?\nТреки останутся.", QMessageBox.Yes|QMessageBox.No) == QMessageBox.Yes:
                if self.current_playlist_name == name: self.current_playlist_name = next((n for n in self.playlists if n!=name), "Библиотека")      # Если удаляем текущий плейлист, переключаемся на другой (или default, если других нет)
                self.playlists.pop(name, None)
                if not self.playlists: self.playlists["Библиотека"] = Playlist("Библиотека")
                self.refresh_pl(); self.save_library()

    def refresh_table(self):
        self.tbl.setRowCount(0)     # Очищаем таблицу перед заполнением
        pl = self.playlists.get(self.current_playlist_name, Playlist(""))
        fields = ["title", "artist", "album", "genre"]
        # Сортировка: getattr берёт поле из объекта Track
        paths = sorted(pl.tracks, key=lambda p: getattr(self.tracks.get(p), self.sort_field, "") or "", reverse=not self.sort_ascending)
        for r, p in enumerate(paths):   # r - номер строки, p - путь к треку
            if not (t := self.tracks.get(p)): continue      # warlus присваивание (одновременно вычисляет и присваивает результат переменной), получаем трек и сразу проверяем
            self.tbl.insertRow(r)   # создание новой строки
            for c, k in enumerate(fields):      # c - номер колонки , k - название поля
                i = QTableWidgetItem(getattr(t, k, ""))     # создаем ячейку
                i.setData(Qt.UserRole, p)     # Cохраняем путь файла
                self.tbl.setItem(r, c, i)       # добавляем ячейку в таблицу
        # Обновляем заголовки
        for i, lbl in enumerate(self.header_labels):
            item = self.tbl.horizontalHeaderItem(i)
            if item: item.setText(lbl.strip() + (" ↑" if fields[i]==self.sort_field and self.sort_ascending else " ↓" if fields[i]==self.sort_field and not self.sort_ascending else ""))

    def on_header_click(self, idx):
        fields = ["title", "artist", "album", "genre"]
        field = fields[idx]
        if self.sort_field == field: self.sort_ascending = not self.sort_ascending      # Меняет направление, если кликнули по той же колонке
        else: self.sort_field, self.sort_ascending = field, True      # Меняет саму колонку
        self.refresh_table()

    # =============================================================================
    # ОПЕРАЦИИ С ТРЕКАМИ И ПЛЕЙЛИСТАМИ
    # =============================================================================
    def add_tracks(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Выберите аудио", "", "Audio (*.mp3 *.wav *.flac *.ogg)")
        if not paths: return
        pl = self.playlists[self.current_playlist_name]
        for p in paths:
            if p in self.tracks:
                if QMessageBox.question(self, "Трек", f"{os.path.basename(p)} уже добавлен. Добавить повторно?", QMessageBox.Yes|QMessageBox.No) == QMessageBox.No: continue
            else: self.tracks[p] = Track.from_file(p)
            if p not in pl.tracks: pl.tracks.append(p)
        self.refresh_table(); self.save_library()

    def create_playlist(self):
        name, ok = QInputDialog.getText(self, "Плейлист", "Название: ")
        if ok and name.strip(): self.playlists[name.strip()] = Playlist(name.strip()); self.refresh_pl(); self.save_library()

    def delete_selected_track(self):
        items = self.tbl.selectedItems()
        if not items:
            QMessageBox.information(self, "Удаление", "Сначала выберите треки.")
            return
        paths = list(dict.fromkeys(item.data(Qt.UserRole) for item in items))
        reply = QMessageBox.question(self, "Удалить треки", f"Удалить {len(paths)} трек(ов) из плейлиста «{self.current_playlist_name}»?", QMessageBox.Yes|QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        pl = self.playlists.get(self.current_playlist_name)
        if not pl:
            return
        if self.current_track_path in paths:      # Если удаляем играющий трек — останавливаем плеер
            pygame.mixer.music.stop(); self.pos_timer.stop(); self.is_paused = False; self._virtual_pos = 0.0; self.current_track_path = ""; self.reset_cover(); self.lbl_t.setText(""); self.lbl_a.setText(""); self.lbl_time.setText("00:00 / 00:00")
        pl.tracks = [x for x in pl.tracks if x not in paths]    # Обновляем таблицу
        self.refresh_table(); self.save_library()

    # =============================================================================
    # ОБЛОЖКА АЛЬБОМА
    # =============================================================================
    def update_cover(self, p):
        pix = QtGui.QPixmap()
        try:
            for tag in ID3(p).values():
                if isinstance(tag, APIC): pix.loadFromData(tag.data); break
        except: pass
        if pix.isNull(): pix = QtGui.QPixmap(320,320); pix.fill(QtGui.QColor("#111111" if self.dark_theme else "#f5f5f5"))
        self.cover.setPixmap(pix)

    # =============================================================================
    # НАВИГАЦИЯ МЕЖДУ ЭКРАНАМИ
    # =============================================================================
    def open_now_playing(self):     # Открывает плеер для выделенного трека. Если трек уже играет, просто переключает экран.
        items = self.tbl.selectedItems()
        if not items: return
        path = items[0].data(Qt.UserRole); self.current_track_path = path
        if (t := self.tracks.get(path)): self.lbl_t.setText(t.title); self.lbl_a.setText(t.artist)
        self.play_track(path); self.stack.setCurrentWidget(self.ply)

    def return_to_player(self):     # Перейти к играющему треку. Если трека нет — показать сообщение.
        if not self.current_track_path: QMessageBox.information(self, "Нет трека", "Сейчас ничего не воспроизводится."); return
        if (t := self.tracks.get(self.current_track_path)): self.lbl_t.setText(t.title); self.lbl_a.setText(t.artist)
        self.update_cover(self.current_track_path); self.stack.setCurrentWidget(self.ply)

    # =============================================================================
    # ЛОГИКА ВОСПРОИЗВЕДЕНИЯ
    # =============================================================================
    def play_track(self, p, pos=0.0):
        try:
            pygame.mixer.music.stop(); pygame.mixer.music.load(p); pygame.mixer.music.play(start=max(0.0, pos))
            self.current_track_path = p; self._virtual_pos = pos; self.is_paused = False
            self.b_play.setText("⏸")
            if (t := self.tracks.get(p)): self.lbl_t.setText(t.title); self.lbl_a.setText(t.artist); self.update_cover(p)
            self.pos_timer.start()
        except Exception as e: QMessageBox.warning(self, "Ошибка", str(e))

    def play_pause(self):
        if not self.current_track_path:
            if (pl := self.playlists.get(self.current_playlist_name)) and pl.tracks: self.play_track(pl.tracks[0])      # Если трек не выбран, то запускаем первый
            return
        if pygame.mixer.music.get_busy() and not self.is_paused: pygame.mixer.music.pause(); self.is_paused = True; self.b_play.setText("▶")    # Если играет и не на паузе — ставим на паузу
        else: self.play_track(self.current_track_path, self._virtual_pos)      # В остальных случаях повторный старт с виртуальной позиции

    def play_next(self):
        pl = self.playlists.get(self.current_playlist_name)
        if not pl or not pl.tracks: return
        m = self.mode.currentText()
        if m == "Случайный порядок": self.play_track(random.choice(pl.tracks)); return
        if m == "Повтор трека": self.play_track(self.current_track_path); return
        if self.current_track_path in pl.tracks:
            idx = pl.tracks.index(self.current_track_path)
            if idx < len(pl.tracks) - 1: self.play_track(pl.tracks[idx + 1])    # Если не последний трек, играем следующий

    def play_prev(self):
        if (pl := self.playlists.get(self.current_playlist_name)) and self.current_track_path in pl.tracks:     # Получем текущий плейлист и проверяем, что текущий трек в нём есть
            idx = pl.tracks.index(self.current_track_path)
            if idx > 0: self.play_track(pl.tracks[idx - 1])     # Если не первый трек, играем предыдущий

    # =============================================================================
    # ПОЗИЦИЯ, ПЕРЕМОТКА, ГРОМКОСТЬ
    # =============================================================================
    def update_position(self):
        if not self.current_track_path or self.slider_dragging: return      # Если трека нет или слайдер перетаскивают - не обновляем позицию
        if not (t := self.tracks.get(self.current_track_path)): return      # Если трека нет в библиотеке
        if self.is_paused: return     # Если на паузе, не двигаем позицию
        self._virtual_pos += 0.2  # 200мс шаг таймера
        if self._virtual_pos >= t.duration and t.duration > 0: self.play_next(); return     # Если трек закончился, запускаем следующий
        total = t.duration if t.duration > 0 else 1.0   # В случае, если файл битый то, его длительность будет равна 1 секунде (трек - ENTICING)
        self.pos_sl.blockSignals(True); self.pos_sl.setMaximum(int(total * 1000)); self.pos_sl.setValue(int(min(self._virtual_pos, total) * 1000)); self.pos_sl.blockSignals(False)     # Блокируем сигналы, устанавливаем максимум (в миллисекундах) и текущее значение, разблокируем сигналы
        self.lbl_time.setText(f"{self._fmt(self._virtual_pos)} / {self._fmt(total)}")   # Обновляем текст времени

    def on_sl_moved(self):      # Двигаем слайдер
        if not self.current_track_path or not (t := self.tracks.get(self.current_track_path)): return   # Если трека нет, не мешаем
        self.lbl_time.setText(f"{self._fmt(self.pos_sl.value()/1000.0)} / {self._fmt(t.duration)}")     # Двигаем слайдер — обновляем текст времени, но не меняем позицию воспроизведения, пока не отпустим

    def seek_position(self):     # Отпустили слайдер
        if not self.current_track_path or not (t := self.tracks.get(self.current_track_path)): return
        p = max(0.0, min(self.pos_sl.value()/1000.0, t.duration)); self._virtual_pos = p; self.play_track(self.current_track_path, p)   # Устанавливаем позицию, обновляем и перезапускаем с новой позиции

    def seek_relative(self, sec):
        if not self.current_track_path or not (t := self.tracks.get(self.current_track_path)): return
        self._virtual_pos = max(0.0, min(self._virtual_pos + sec, t.duration)); self.play_track(self.current_track_path, self._virtual_pos)     # Двигаем позицию на sec секунд, обновляем и перезапускаем с новой позиции

    def change_volume(self, v):
        pygame.mixer.music.set_volume(max(0.0, min(1.0, v / 100.0)))

    @staticmethod
    def _fmt(s):
        m, sec = divmod(int(s), 60); return f"{m:02d}:{sec:02d}"   # Форматирование времени в MM:SS (divmod возвращает пару (частное, остаток)(02d - это форматирование с ведущими нулями в целом виде 2 цифры)

    # =============================================================================
    # ГОРЯЧИЕ КЛАВИШИ
    # =============================================================================
    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Space: e.accept(); self.play_pause(); return
        if k == Qt.Key_Escape: e.accept(); self.stack.setCurrentWidget(self.lib); return
        if k == Qt.Key_Left: e.accept(); self.seek_relative(-10); return
        if k == Qt.Key_Right: e.accept(); self.seek_relative(10); return
        if k == Qt.Key_Up: e.accept(); self.vol.setValue(self.vol.value() + 5); return
        if k == Qt.Key_Down: e.accept(); self.vol.setValue(self.vol.value() - 5); return
        super().keyPressEvent(e)

    # =============================================================================
    # КОНТЕКСТНОЕ МЕНЮ ТРЕКОВ (ПКМ)
    # =============================================================================
    def on_track_context_menu(self, pos):
        items = self.tbl.selectedItems()
        if not items: return
        paths = list(dict.fromkeys(item.data(Qt.UserRole) for item in items))   # Собираем уникальные пути треков
        menu = QtWidgets.QMenu(self)
        menu.addAction("Удалить из плейлиста").triggered.connect(lambda: self.remove_from_playlist(paths))      # lambda - когда нажмут, тогда вызови
        menu.addAction("Добавить в плейлист").triggered.connect(lambda: self.add_to_playlist_dialog(paths))
        menu.exec_(self.tbl.mapToGlobal(pos))       # Перевод координат в экранные (кликнул здесь - меню открылось здесь) (exec_ - ожидание действия пользователя)

    def remove_from_playlist(self, paths):
        pl = self.playlists.get(self.current_playlist_name)
        if not pl: return
        for p in paths:
            if p in pl.tracks: pl.tracks.remove(p)
        self.refresh_pl(); self.save_library()

    def add_to_playlist_dialog(self, paths):
        dlg = QtWidgets.QDialog(self); dlg.setWindowTitle("Добавить треки"); dlg.resize(280, 180)
        lay = QtWidgets.QVBoxLayout(dlg)
        lw = QtWidgets.QListWidget(); lw.addItems(list(self.playlists.keys())); lay.addWidget(lw)   # Список плейлистов
        def do_add():
            it = lw.currentItem()   # Получаем выбранный элемент списка
            if it:      # Если выбран
                pl = self.playlists[it.text()]      # Получаем обьект по имени
                for p in paths:     # Перебираем все выбранные
                    if p not in pl.tracks: pl.tracks.append(p)      # Проверяем нет ли уже трека в плейлисте и добавляем
                self.refresh_pl(); self.save_library(); dlg.accept()        # accept - закрывает как "ок"
            else: QMessageBox.warning(dlg, "Внимание", "Выберите плейлист из списка")
        def create_new():
            name, ok = QInputDialog.getText(dlg, "Новый плейлист", "Имя:")
            if ok and name.strip():
                name = name.strip()
                self.playlists[name] = Playlist(name)
                for p in paths: self.playlists[name].tracks.append(p)
                self.refresh_pl(); self.save_library(); dlg.accept()
        b1 = QtWidgets.QPushButton("Добавить в выбранный"); b1.clicked.connect(do_add)      # do_add - без скобок, потому что передаем функцию, а не запускаем сразу
        b2 = QtWidgets.QPushButton("Создать новый и добавить"); b2.clicked.connect(create_new)
        lay.addWidget(b1); lay.addWidget(b2)
        lw.itemDoubleClicked.connect(lambda _: do_add())      # _: - переменная есть, но не нужна
        dlg.exec_()

# =============================================================================
# ТОЧКА ВХОДА
# =============================================================================
def main(): app = QApplication(sys.argv); w = AudioPlayer(); w.show(); sys.exit(app.exec_())
if __name__ == "__main__": main()