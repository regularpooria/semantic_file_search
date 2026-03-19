from __future__ import annotations

import os
import platform
import subprocess
import sys
import importlib
import traceback
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from utils import (
    add_search_location,
    close_database_connection,
    connect_database,
    embed_files,
    embed_text,
    ensure_database_schema,
    fetch_search_locations,
    has_search_locations,
    load_image_model,
    load_text_model,
    remove_search_location,
    search,
    search_and_insert_new_files,
    unload_image_model,
    reset_database,
    unload_text_model,
)

try:
    from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
    from PySide6.QtGui import QColor, QFont, QIcon, QPalette
    from PySide6.QtWidgets import (
        QApplication,
        QFrame,
        QGraphicsDropShadowEffect,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QProgressBar,
        QSplitter,
        QVBoxLayout,
        QWidget,
        QStyle,
        QMessageBox,
        QPushButton,
        QStackedWidget,
        QFileDialog,
        QListView,
        QProgressDialog,
    )
except ImportError:
    try:
        qt_core = importlib.import_module("PyQt6.QtCore")
        qt_gui = importlib.import_module("PyQt6.QtGui")
        qt_widgets = importlib.import_module("PyQt6.QtWidgets")

        QObject = qt_core.QObject
        QRunnable = qt_core.QRunnable
        Qt = qt_core.Qt
        QThreadPool = qt_core.QThreadPool
        QTimer = qt_core.QTimer
        Signal = qt_core.pyqtSignal

        QColor = qt_gui.QColor
        QFont = qt_gui.QFont
        QIcon = qt_gui.QIcon
        QPalette = qt_gui.QPalette

        QApplication = qt_widgets.QApplication
        QFrame = qt_widgets.QFrame
        QGraphicsDropShadowEffect = qt_widgets.QGraphicsDropShadowEffect
        QHBoxLayout = qt_widgets.QHBoxLayout
        QLabel = qt_widgets.QLabel
        QLineEdit = qt_widgets.QLineEdit
        QListWidget = qt_widgets.QListWidget
        QListWidgetItem = qt_widgets.QListWidgetItem
        QMainWindow = qt_widgets.QMainWindow
        QProgressBar = qt_widgets.QProgressBar
        QSplitter = qt_widgets.QSplitter
        QVBoxLayout = qt_widgets.QVBoxLayout
        QWidget = qt_widgets.QWidget
        QStyle = qt_widgets.QStyle
        QMessageBox = qt_widgets.QMessageBox
        QPushButton = qt_widgets.QPushButton
        QStackedWidget = qt_widgets.QStackedWidget
        QFileDialog = qt_widgets.QFileDialog
        QListView = qt_widgets.QListView
        QProgressDialog = qt_widgets.QProgressDialog
    except ImportError as exc:
        raise RuntimeError(
            "Install a Qt binding first: pip install PySide6 (recommended) or pip install PyQt6"
        ) from exc


LOG_DIR = Path.home() / ".local" / "state" / "semantic-file-search"
LOG_FILE = LOG_DIR / "spotlight.log"
PROJECT_ROOT = Path(__file__).resolve().parent
SEARCH_ICON_PATH = PROJECT_ROOT / "assets" / "search.png"
SETTINGS_ICON_PATH = PROJECT_ROOT / "assets" / "setting.png"


def _append_log(message: str) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(message.rstrip() + "\n")
    except Exception:
        pass


def _init_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _append_log(
        f"[{datetime.now().isoformat(timespec='seconds')}] Spotlight app started. PID={os.getpid()}"
    )

    def _excepthook(exc_type, exc_value, exc_tb) -> None:
        trace = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        _append_log(
            f"[{datetime.now().isoformat(timespec='seconds')}] Unhandled exception:\n{trace}"
        )
        try:
            sys.__stderr__.write(trace)
        except Exception:
            pass

    sys.excepthook = _excepthook


def _log_exception(context: str, exc: Exception) -> str:
    timestamp = datetime.now().isoformat(timespec="seconds")
    trace = traceback.format_exc()
    payload = f"[{timestamp}] {context}: {exc}\n{trace}\n"
    _append_log(payload)
    return str(LOG_FILE)


@dataclass
class SearchResult:
    file_id: int
    uri: str
    file_type: str
    distance: float
    source: str


class WorkerSignals(QObject):
    ready = Signal(object)
    error = Signal(str)


class SearchWorker(QRunnable):
    def __init__(
        self, request_id: int, query_text: str, k: int, end_result_k: int
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.query_text = query_text
        self.k = k
        self.end_result_k = end_result_k
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            embeddings = embed_text(self.query_text)
            rows = search(embeddings, self.k, self.end_result_k)
            try:
                self.signals.ready.emit((self.request_id, rows))
            except RuntimeError:
                return
        except Exception as exc:
            log_path = _log_exception("SearchWorker.run", exc)
            try:
                self.signals.error.emit(f"{exc}\nSee log: {log_path}")
            except RuntimeError:
                return


class PreloadWorker(QRunnable):
    def __init__(self) -> None:
        super().__init__()
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            load_text_model()
            load_image_model()
            try:
                self.signals.ready.emit(True)
            except RuntimeError:
                return
        except Exception as exc:
            log_path = _log_exception("PreloadWorker.run", exc)
            try:
                self.signals.error.emit(f"{exc}\nSee log: {log_path}")
            except RuntimeError:
                return


class SpotlightWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Spotlight Semantic Search")
        self.setMinimumSize(820, 460)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )

        self.thread_pool = QThreadPool.globalInstance()
        self._last_request_id = 0
        self._models_ready = False
        self._loading_tick = 0
        self._loading_message = "Loading models"
        self._is_closing = False
        self._prompting_locations = False
        self.card: Any = None
        self.stack: Any = None
        self.page_search: Any = None
        self.page_settings: Any = None
        self.settings_button: Any = None
        self.back_button: Any = None
        self.locations_list: Any = None

        self._build_ui()
        self._fit_to_screen()
        self._start_preload()

    def _build_ui(self) -> None:
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#f2f4f8"))
        self.setPalette(palette)

        root = QWidget(self)
        self.setCentralWidget(root)
        root.setObjectName("overlayRoot")
        root.setStyleSheet(
            """
            QWidget#overlayRoot {
                background: rgba(12, 16, 24, 92);
            }
            """
        )
        outer = QVBoxLayout(root)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.addStretch(1)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)

        card = QFrame()
        self.card = card
        card.setMinimumWidth(980)
        card.setMaximumWidth(1200)
        card.setObjectName("card")
        card.setStyleSheet(
            """
            QFrame#card {
                background: rgba(255, 255, 255, 242);
                border: 1px solid rgba(214, 217, 223, 200);
                border-radius: 18px;
            }
            """
        )

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(28)
        shadow.setColor(QColor(0, 0, 0, 40))
        shadow.setOffset(0, 8)
        card.setGraphicsEffect(shadow)

        row.addWidget(card)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(2)

        body = QVBoxLayout(card)
        body.setContentsMargins(20, 18, 20, 20)
        body.setSpacing(12)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(10)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search files semantically...")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setFont(QFont("SF Pro Text", 16))

        search_icon = QIcon(str(SEARCH_ICON_PATH))
        if search_icon.isNull():
            search_icon = QIcon.fromTheme("system-search")
        if search_icon.isNull():
            search_icon = self.style().standardIcon(
                QStyle.StandardPixmap.SP_FileDialogContentsView
            )
        icon_action = self.search_box.addAction(
            search_icon, QLineEdit.ActionPosition.LeadingPosition
        )
        icon_action.setEnabled(False)

        self.search_box.setStyleSheet(
            """
            QLineEdit {
                border: 1px solid #c7ccd4;
                border-radius: 12px;
                padding: 12px 14px;
                background: #fbfcff;
                selection-background-color: #1f6feb;
            }
            QLineEdit:placeholder {
                color: #98a1b2;
            }
            QLineEdit:focus {
                border: 2px solid #1f6feb;
                background: white;
            }
            """
        )
        top_row.addWidget(self.search_box, stretch=1)

        self.settings_button = QPushButton()
        self.settings_button.setFixedSize(46, 46)
        self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        settings_icon = QIcon(str(SETTINGS_ICON_PATH))
        if settings_icon.isNull():
            settings_icon = self.style().standardIcon(
                QStyle.StandardPixmap.SP_FileDialogDetailedView
            )
        self.settings_button.setIcon(settings_icon)
        self.settings_button.setIconSize(self.settings_button.size() * 0.45)
        self.settings_button.setStyleSheet(
            """
            QPushButton {
                border: 1px solid #c7ccd4;
                border-radius: 12px;
                background: #fbfcff;
            }
            QPushButton:hover {
                background: #eef3fb;
            }
            """
        )
        top_row.addWidget(self.settings_button)
        body.addLayout(top_row)

        self.loading_bar = QProgressBar()
        self.loading_bar.setRange(0, 0)
        self.loading_bar.setTextVisible(False)
        self.loading_bar.setFixedHeight(7)
        self.loading_bar.setStyleSheet(
            """
            QProgressBar {
                border: 0;
                border-radius: 3px;
                background: #e9edf4;
            }
            QProgressBar::chunk {
                border-radius: 3px;
                background: #2b6ee7;
            }
            """
        )
        body.addWidget(self.loading_bar)

        self.stack = QStackedWidget()

        self.page_search = QWidget()
        page_search_layout = QVBoxLayout(self.page_search)
        page_search_layout.setContentsMargins(0, 0, 0, 0)
        page_search_layout.setSpacing(12)

        section_row = QHBoxLayout()
        section_row.setSpacing(12)
        text_label = QLabel("Text")
        image_label = QLabel("Image")
        for label in (text_label, image_label):
            label.setFont(QFont("SF Pro Display", 12, QFont.Weight.DemiBold))
            label.setStyleSheet("color: #253248;")
        section_row.addWidget(text_label)
        section_row.addStretch(1)
        section_row.addWidget(image_label)
        page_search_layout.addLayout(section_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.text_results = QListWidget()
        self.image_results = QListWidget()
        for widget in (self.text_results, self.image_results):
            widget.setAlternatingRowColors(True)
            widget.setStyleSheet(
                """
                QListWidget {
                    border: 1px solid #d5dbe5;
                    border-radius: 12px;
                    background: #fdfefe;
                    alternate-background-color: #f7f9fc;
                    padding: 4px;
                }
                QListWidget::item {
                    padding: 8px 10px;
                    margin: 2px;
                    border-radius: 8px;
                }
                QListWidget::item:selected {
                    background: #d9e8ff;
                    color: #112545;
                }
                """
            )

        splitter.addWidget(self.text_results)
        splitter.addWidget(self.image_results)
        splitter.setSizes([540, 420])
        page_search_layout.addWidget(splitter, stretch=1)

        self.page_settings = QWidget()
        page_settings_layout = QVBoxLayout(self.page_settings)
        page_settings_layout.setContentsMargins(0, 0, 0, 0)
        page_settings_layout.setSpacing(10)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        self.back_button = QPushButton("Back")
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.setFixedHeight(36)
        self.back_button.setStyleSheet(
            """
            QPushButton {
                border: 1px solid #c7ccd4;
                border-radius: 10px;
                padding: 6px 14px;
                background: #fbfcff;
            }
            QPushButton:hover {
                background: #eef3fb;
            }
            """
        )
        settings_title = QLabel("Settings")
        settings_title.setFont(QFont("SF Pro Display", 13, QFont.Weight.DemiBold))
        settings_title.setStyleSheet("color: #253248;")
        header_row.addWidget(self.back_button)
        header_row.addWidget(settings_title)
        header_row.addStretch(1)
        page_settings_layout.addLayout(header_row)

        locations_title = QLabel("Search Locations")
        locations_title.setStyleSheet("color: #253248;")
        locations_title.setFont(QFont("SF Pro Display", 12, QFont.Weight.DemiBold))
        page_settings_layout.addWidget(locations_title)

        self.locations_list = QListWidget()
        self.locations_list.setSelectionMode(QListView.SelectionMode.SingleSelection)
        self.locations_list.setStyleSheet(
            """
            QListWidget {
                border: 1px solid #d5dbe5;
                border-radius: 12px;
                background: #fdfefe;
                padding: 4px;
                min-height: 140px;
            }
            QListWidget::item {
                padding: 8px 10px;
                margin: 2px;
                border-radius: 8px;
            }
            QListWidget::item:selected {
                background: #d9e8ff;
                color: #112545;
            }
            """
        )
        page_settings_layout.addWidget(self.locations_list)

        location_actions = QHBoxLayout()
        location_actions.setSpacing(8)
        self.add_location_button = QPushButton("Add Location")
        self.remove_location_button = QPushButton("Remove Selected")
        for btn in (self.add_location_button, self.remove_location_button):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(36)
            btn.setStyleSheet(
                """
                QPushButton {
                    border: 1px solid #c7ccd4;
                    border-radius: 10px;
                    padding: 6px 14px;
                    background: #fbfcff;
                }
                QPushButton:hover {
                    background: #eef3fb;
                }
                """
            )
        location_actions.addWidget(self.add_location_button)
        location_actions.addWidget(self.remove_location_button)
        location_actions.addStretch(1)
        page_settings_layout.addLayout(location_actions)

        db_actions_title = QLabel("Database")
        db_actions_title.setStyleSheet("color: #253248;")
        db_actions_title.setFont(QFont("SF Pro Display", 12, QFont.Weight.DemiBold))
        page_settings_layout.addWidget(db_actions_title)

        self.reset_db_button = QPushButton("Reset Database")
        self.search_new_files_button = QPushButton("Search New Files")
        self.embed_unseen_button = QPushButton("Embed Unseen Files")
        for btn in (
            self.reset_db_button,
            self.search_new_files_button,
            self.embed_unseen_button,
        ):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(36)
            btn.setStyleSheet(
                """
                QPushButton {
                    border: 1px solid #c7ccd4;
                    border-radius: 10px;
                    padding: 6px 14px;
                    background: #fbfcff;
                    text-align: left;
                }
                QPushButton:hover {
                    background: #eef3fb;
                }
                """
            )
            page_settings_layout.addWidget(btn)
        page_settings_layout.addStretch(1)

        self.stack.addWidget(self.page_search)
        self.stack.addWidget(self.page_settings)
        body.addWidget(self.stack, stretch=1)

        self.status = QLabel("Loading models...")
        self.status.setStyleSheet("color: #5f6b7d;")
        body.addWidget(self.status)

        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(220)
        self.debounce.timeout.connect(self._trigger_search)

        self.loading_timer = QTimer(self)
        self.loading_timer.setInterval(220)
        self.loading_timer.timeout.connect(self._tick_loading)

        self.search_box.textChanged.connect(self._on_query_changed)
        self.text_results.itemActivated.connect(self._open_from_item)
        self.image_results.itemActivated.connect(self._open_from_item)
        self.settings_button.clicked.connect(self._show_settings)
        self.back_button.clicked.connect(self._show_search)
        self.add_location_button.clicked.connect(self._add_search_location)
        self.remove_location_button.clicked.connect(self._remove_selected_location)
        self.reset_db_button.clicked.connect(self._reset_database)
        self.search_new_files_button.clicked.connect(self._search_new_files)
        self.embed_unseen_button.clicked.connect(self._embed_unseen_files)

        self._refresh_search_locations_ui()

    def _fit_to_screen(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        self.setGeometry(available)

    def _start_preload(self) -> None:
        self._start_loading_animation("Loading models")
        worker = PreloadWorker()
        worker.signals.ready.connect(self._on_models_ready)
        worker.signals.error.connect(self._on_search_error)
        self.thread_pool.start(worker)

    def _start_loading_animation(self, message: str) -> None:
        self._loading_message = message
        self._loading_tick = 0
        self.search_box.setEnabled(False)
        self.loading_bar.show()
        self.loading_timer.start()
        self._tick_loading()

    def _stop_loading_animation(self) -> None:
        self.loading_timer.stop()
        self.loading_bar.hide()
        self.search_box.setEnabled(True)

    def _tick_loading(self) -> None:
        dots = "." * ((self._loading_tick % 3) + 1)
        self._loading_tick += 1
        self._set_status(f"{self._loading_message}{dots}")

    def _on_models_ready(self, _ok: object) -> None:
        self._models_ready = True
        self._stop_loading_animation()
        self._set_status("Ready")
        self.search_box.setFocus()
        self._prompt_for_search_location_if_missing()

    def _load_search_locations(self) -> list[str]:
        return fetch_search_locations()

    def _refresh_search_locations_ui(self) -> None:
        self.locations_list.clear()
        for path in self._load_search_locations():
            item = QListWidgetItem(path)
            item.setData(Qt.ItemDataRole.UserRole, path)
            self.locations_list.addItem(item)

    def _has_search_locations(self) -> bool:
        return has_search_locations()

    def _prompt_for_search_location_if_missing(self) -> None:
        if self._prompting_locations:
            return
        if self._has_search_locations():
            return

        self._prompting_locations = True
        self._show_settings()
        QMessageBox.information(
            self,
            "Add Search Locations",
            "No search locations configured yet. Please add at least one folder.",
        )
        self._add_search_location()
        self._prompting_locations = False

    def _show_settings(self) -> None:
        self._refresh_search_locations_ui()
        self.stack.setCurrentWidget(self.page_settings)
        self._set_status("Settings")

    def _show_search(self) -> None:
        self.stack.setCurrentWidget(self.page_search)
        self._prompt_for_search_location_if_missing()
        self.search_box.setFocus()

    def _add_search_location(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select Search Location")
        if not path:
            self._set_status("No location selected")
            return

        inserted = add_search_location(path)

        self._refresh_search_locations_ui()
        if inserted:
            self._set_status(f"Added search location: {path}")
        else:
            self._set_status(f"Search location already exists: {path}")

    def _remove_selected_location(self) -> None:
        item = self.locations_list.currentItem()
        if item is None:
            self._set_status("Select a location to remove")
            return

        path = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if not path:
            return

        remove_search_location(path)

        self._refresh_search_locations_ui()
        self._set_status(f"Removed search location: {path}")
        self._prompt_for_search_location_if_missing()

    def _reset_database(self) -> None:
        confirm = QMessageBox.warning(
            self,
            "Reset Database",
            "Are you sure you want to reset the database? This will clear text/image embeddings and mark files as unembedded.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        confirm_again = QMessageBox.question(
            self,
            "Confirm Reset",
            "Are you absolutely sure? This action cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm_again != QMessageBox.StandardButton.Yes:
            self._set_status("Reset canceled")
            return

        reset_database()

        self._set_status("Database reset completed")

    def _search_new_files(self) -> None:
        roots = [path for path in self._load_search_locations() if os.path.isdir(path)]
        if not roots:
            QMessageBox.warning(
                self,
                "No Valid Locations",
                "Add at least one valid search location in Settings first.",
            )
            self._set_status("No valid search locations")
            return

        self._set_status("Scanning configured locations...")
        QApplication.processEvents()

        summary = search_and_insert_new_files(roots=roots, include_hidden=False)
        total_found = int(summary.get("total_found", 0))
        inserted = int(summary.get("inserted", 0))
        duplicates = int(summary.get("duplicates", 0))

        self._set_status(
            f"Scan done. Found: {total_found} | Inserted: {inserted} | Existing skipped: {duplicates}"
        )
        QMessageBox.information(
            self,
            "Search Complete",
            (
                f"Scanned locations: {len(roots)}\n"
                f"Found files: {total_found}\n"
                f"Inserted new files: {inserted}\n"
                f"Skipped existing files: {duplicates}"
            ),
        )

    def _todo_search_new_files(self) -> None:
        QMessageBox.information(
            self,
            "TODO",
            "TODO: implement scan for new files from configured search locations.",
        )

    def _todo_embed_unseen_files(self) -> None:
        self._embed_unseen_files()

    def _embed_unseen_files(self) -> None:
        self._set_status("Preparing embedding...")

        progress = QProgressDialog("Starting embedding...", None, 0, 0, self)
        progress.setWindowTitle("Embedding Files")
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setCancelButton(None)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.show()
        QApplication.processEvents()

        def _on_progress(message: str) -> None:
            progress.setLabelText(message)
            self._set_status(message)
            QApplication.processEvents()

        summary = embed_files(progress_callback=_on_progress)
        progress.close()

        total = int(summary.get("total_unembedded", 0))
        embedded_docs = int(summary.get("embedded_documents", 0))
        embedded_images = int(summary.get("embedded_images", 0))
        skipped = int(summary.get("skipped", 0))
        failed = int(summary.get("failed", 0))

        self._set_status(
            f"Embed done. Total: {total} | Docs: {embedded_docs} | Images: {embedded_images} | Failed: {failed} | Skipped: {skipped}"
        )
        QMessageBox.information(
            self,
            "Embed Complete",
            (
                f"Total unembedded inspected: {total}\n"
                f"Embedded documents: {embedded_docs}\n"
                f"Embedded images: {embedded_images}\n"
                f"Failed: {failed}\n"
                f"Skipped: {skipped}"
            ),
        )

    def _set_status(self, message: str) -> None:
        self.status.setText(message)

    def _on_query_changed(self, _value: str) -> None:
        if not self._models_ready:
            return
        if not self._has_search_locations():
            self._prompt_for_search_location_if_missing()
            return
        if not self.search_box.text().strip():
            self.text_results.clear()
            self.image_results.clear()
            self._set_status("Ready")
            return
        self._set_status("Typing...")
        self.debounce.start()

    def _trigger_search(self) -> None:
        if not self._models_ready:
            return
        if not self._has_search_locations():
            self._prompt_for_search_location_if_missing()
            return

        query = self.search_box.text().strip()
        if not query:
            return

        self._last_request_id += 1
        req_id = self._last_request_id

        self._set_status("Embedding + searching...")
        worker = SearchWorker(req_id, query, k=30, end_result_k=40)
        worker.signals.ready.connect(self._on_search_ready)
        worker.signals.error.connect(self._on_search_error)
        self.thread_pool.start(worker)

    def _on_search_ready(self, payload: object) -> None:
        request_id, rows = payload
        if request_id != self._last_request_id:
            return

        parsed: list[SearchResult] = []
        for row in rows:
            parsed.append(
                SearchResult(
                    file_id=int(row.get("id", -1)),
                    uri=str(row.get("uri", "")),
                    file_type=str(row.get("type", "")),
                    distance=float(row.get("distance", 0.0)),
                    source=str(row.get("source", "")),
                )
            )

        text_section = [r for r in parsed if r.source == "text"]
        image_section = [r for r in parsed if r.source == "image"]

        # Keep UI balanced and fast.
        self._fill_list(self.text_results, text_section[:20])
        self._fill_list(self.image_results, image_section[:20])

        self._set_status(
            f"Text: {len(text_section)} result(s) | Image: {len(image_section)} result(s)"
        )

    def _fill_list(self, widget: Any, results: list[SearchResult]) -> None:
        widget.clear()
        if not results:
            item = QListWidgetItem("No matches")
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            widget.addItem(item)
            return

        for result in results:
            label = os.path.basename(result.uri) or result.uri
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, result.uri)
            widget.addItem(item)

    def _on_search_error(self, message: str) -> None:
        self._stop_loading_animation()
        self._models_ready = False
        self._set_status(f"Search error: {message}")
        QMessageBox.critical(
            self,
            "Semantic Spotlight Error",
            f"{message}\n\nFull log: {LOG_FILE}",
        )

    def _open_from_item(self, item: Any) -> None:
        path_data = item.data(Qt.ItemDataRole.UserRole)
        if not path_data:
            return
        path = str(path_data)
        if not os.path.exists(path):
            self._set_status(f"Missing file: {path}")
            return
        try:
            self._open_path(path)
        except Exception as exc:
            self._set_status(f"Open failed: {exc}")

    @staticmethod
    def _open_path(path: str) -> None:
        system_name = platform.system().lower()
        if system_name == "windows":
            os.startfile(path)  # type: ignore[attr-defined]
            return
        if system_name == "darwin":
            subprocess.run(["open", path], check=True)
            return
        subprocess.run(["xdg-open", path], check=True)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self._is_closing:
            event.accept()
            return

        self._is_closing = True
        self.search_box.setEnabled(False)
        self._start_loading_animation("Unloading models")
        self._set_status("Unloading models...")
        QApplication.processEvents()

        unload_text_model()
        unload_image_model()

        self._stop_loading_animation()
        self._set_status("Closed")
        super().closeEvent(event)

        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(0, app.quit)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if self._is_closing or self.card is None:
            super().mousePressEvent(event)
            return

        point = event.position().toPoint()
        if not self.card.geometry().contains(point):
            self.close()
            event.accept()
            return

        super().mousePressEvent(event)


def main() -> None:
    _init_logging()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    window = SpotlightWindow()
    window.show()
    window.raise_()
    window.activateWindow()
    QTimer.singleShot(0, window.search_box.setFocus)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
