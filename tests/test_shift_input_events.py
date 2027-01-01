"""Late Qt events must be harmless when the manual tab is being torn down."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "main"))

from gui_manual_tab import _handle_shift_input_events


def test_child_event_after_shift_input_is_cleared():
    window = SimpleNamespace()
    event = QEvent(QEvent.Type.ChildRemoved)
    assert _handle_shift_input_events(window, window, event) is False


def test_return_on_empty_shift_input_still_resets_and_unfocuses():
    editor = Mock()
    editor.text.return_value = " "
    window = SimpleNamespace(shift_input=editor)
    event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    assert _handle_shift_input_events(window, editor, event) is True
    editor.setText.assert_called_once_with("0")
    editor.clearFocus.assert_called_once_with()
