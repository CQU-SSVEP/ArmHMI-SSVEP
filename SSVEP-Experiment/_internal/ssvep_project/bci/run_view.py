"""The whole-experiment screen: progress first, then the signal, the devices and one row per trial."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFormLayout, QHBoxLayout, QHeaderView, QProgressBar, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .home import table
from .plots import Waveform
from .storage.history import STATUS
from .stimuli import is_correct, outcome, target_text
from .style import CENTER, GREEN, INK, MUTED, RED, elastic, label, panel
from .values import compact

PHASES = {"component": "准备", "cue": "目标提示", "feedback": "已确认，等待试次结束",
          "rating": "疲劳评分", "rest": "休息", "block_rest": "组间休息", "paused": "已暂停"}
GAP = "\u00a0"


def clock(seconds):
    seconds = max(0, round(seconds))
    hours, rest = divmod(seconds, 3600)
    return (f"{hours}:" if hours else "") + f"{rest // 60:02d}:{rest % 60:02d}"


class RunView(QWidget):
    def __init__(self, display=None):
        super().__init__()
        self.session = None
        self.shown_attempts = 0
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 6, 6, 6)
        column.setSpacing(6)

        box, _, head, body = panel("进度")
        head.addStretch()
        self.elapsed = label("", 12, MUTED)
        head.addWidget(self.elapsed)
        content = QVBoxLayout()
        content.setContentsMargins(12, 10, 12, 12)
        content.setSpacing(8)
        line = QHBoxLayout()
        line.setSpacing(18)
        self.position = label("尚未开始", 20, INK, True)
        self.phase = label("", 15, MUTED)
        self.remaining = label("", 15, INK)
        line.addWidget(self.position)
        line.addWidget(self.phase)
        line.addStretch()
        line.addWidget(self.remaining)
        content.addLayout(line)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        content.addWidget(self.bar)
        body.addLayout(content)
        column.addWidget(box)

        middle = QHBoxLayout()
        middle.setSpacing(6)
        box, _, head, body = panel("信号")
        head.addStretch()
        self.signal = elastic(label("", 12, MUTED))
        head.addWidget(self.signal, 1)
        self.wave = Waveform(display)
        head.addWidget(self.wave.display.button())
        self.wave.hint = "实验开始后显示各通道信号"
        body.addWidget(self.wave, 1)
        middle.addWidget(box, 1)
        box, _, _, body = panel("状态")
        box.setFixedWidth(320)
        self.facts = QFormLayout()
        self.facts.setContentsMargins(12, 10, 12, 10)
        self.facts.setHorizontalSpacing(14)
        self.facts.setVerticalSpacing(8)
        self.values = {}
        for key, name in (("data", "数据"), ("record", "平台记录"), ("recorder", "Recorder"),
                          ("display", "被试屏幕"), ("arm", "机械臂"), ("note", "提示")):
            value = label("", 13)
            value.setWordWrap(True)
            caption = label(name, 13, MUTED)
            self.facts.addRow(caption, value)
            self.values[key] = (caption, value)
        body.addLayout(self.facts)
        body.addStretch()
        middle.addWidget(box)
        column.addLayout(middle, 5)

        box, _, head, body = panel("试次")
        head.addStretch()
        self.score = label("", 12, MUTED)
        head.addWidget(self.score)
        self.trials = table(["序号", "组", "目标", "结果", "状态"])
        header = self.trials.horizontalHeader()
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for col, width in ((0, 64), (1, 52), (2, 150), (4, 150)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.trials.setColumnWidth(col, width)
        self.trials.setSelectionMode(self.trials.SelectionMode.NoSelection)
        self.trials.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        body.addWidget(self.trials)
        column.addWidget(box, 4)

    def show_fact(self, key, text, warn=False):
        caption, value = self.values[key]
        caption.setVisible(bool(text))
        value.setVisible(bool(text))
        value.setText(text)
        value.setStyleSheet(f"font-size:13px;color:{RED if warn else INK};")

    def start(self, session, facts):
        """facts: text for data, display, arm and recorder. An empty text hides that line."""
        self.session = session
        self.shown_attempts = 0
        self.trials.setRowCount(0)
        self.score.clear()
        self.wave.session = session
        self.wave.window = None
        for key in ("data", "display", "arm", "recorder", "note"):
            self.show_fact(key, facts.get(key, ""))
        self.show_fact("record", f"正在写入 {session.directory.name}")
        self.values["record"][1].setToolTip(str(session.directory))
        self.bar.setRange(0, len(session.trials))
        self.refresh(0)

    def refresh(self, elapsed):
        s = self.session
        p = s.progress()
        if p["blocks"] > 1:
            text = f"第 {p['block']} / {p['blocks']} 组{GAP*3}第 {p['trial']} / {p['per_block']} 个试次"
        else:
            text = f"第 {p['number']} / {p['total']} 个试次"
        self.position.setText(text)
        self.bar.setValue(p["complete"])
        phase = s.active_name if s.phase == "running" else PHASES.get(s.phase, "")
        if s.phase == "block_rest" and s.block_rest_end is not None:
            phase += f" {max(0, s.block_rest_end - s.clock) / s.rate:.0f}{GAP}s"
        self.phase.setText(phase)
        self.remaining.setText(f"剩余约 {clock(p['remaining_s'])}" if not s.done else "")
        self.elapsed.setText(f"已用 {clock(elapsed)}")
        self.signal.setText(f"{len(s.info.channels)} 通道{GAP*3}{s.rate:g}{GAP}Hz")
        self.sync_attempts()
        self.wave.update()

    def sync_attempts(self):
        s = self.session
        for row in s.attempts[self.shown_attempts:]:
            decision = row.get("decision")
            result = "—" if decision is None else compact(decision)
            if isinstance(decision, (int, float)) and s.info.frequencies:
                result += f"{GAP}Hz"
            right = is_correct(row)
            if right is not None:
                result += "   正确" if right else "   错误"
            status = STATUS.get(row["status"], row["status"])
            if row["status"] == "interrupted":
                status = "暂停，已作废"
            elif row["status"] == "complete" and row.get("fatigue") is not None:
                status += f"，疲劳 {row['fatigue']}"
            values = [str(row["trial"]), str(row.get("block", 1)),
                      target_text(row), result, status]
            number = self.trials.rowCount()
            self.trials.insertRow(number)
            for col, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setTextAlignment(CENTER if col < 2 else Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                if row["status"] != "complete":
                    cell.setForeground(Qt.GlobalColor.gray)
                self.trials.setItem(number, col, cell)
            self.trials.scrollToBottom()
        self.shown_attempts = len(s.attempts)
        # A trial without a decision counts too, as in the statistics page.
        scored = [result for a in s.attempts if a["valid"] and (result := outcome(a))] if s.classifies else []
        if scored:
            self.score.setText(f"识别正确 {scored.count('correct')} / {len(scored)}")

    def show_paused(self, note):
        self.phase.setText(f"已暂停{GAP*2}·{GAP*2}{note}")
        self.remaining.clear()

    def finish(self, summary, error=None):
        s = self.session
        self.refresh_after_stop()
        summary = summary or dict(status="failed", valid_trials=0)
        complete = summary["status"] == "complete"
        self.position.setText("实验完成" if complete else "实验失败" if error else "实验已中止")
        self.position.setStyleSheet(f"font-size:20px;color:{GREEN if complete else RED if error else INK};"
                                    "font-weight:600;")
        self.phase.setText(f"有效试次 {summary['valid_trials']} / {len(s.trials)}")
        self.remaining.clear()
        self.show_fact("record", f"已保存 {s.directory.name}")
        if error:
            self.show_fact("note", str(error), warn=True)

    def refresh_after_stop(self):
        self.sync_attempts()
        self.bar.setValue(sum(a["status"] == "complete" for a in self.session.attempts))
        self.wave.update()

    def reset_title(self):
        self.position.setStyleSheet("font-size:20px;color:%s;font-weight:600;" % INK)
