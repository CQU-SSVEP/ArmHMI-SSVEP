"""Constant-space session statistics. Times are local software measurements."""
from dataclasses import dataclass


@dataclass
class Timing:
    count: int = 0
    total: float = 0
    peak: float = 0

    def add(self, ms):
        self.count += 1
        self.total += ms
        self.peak = max(self.peak, ms)

    def report(self):
        return dict(count=self.count, mean_ms=round(self.total / self.count, 3) if self.count else None,
                    max_ms=round(self.peak, 3) if self.count else None)


class Performance:
    def __init__(self, rate, step, clock):
        self.clock = clock
        self.budget_ms = 1000 * step / rate
        self.inference = Timing()
        self.dispatch_lag = Timing()
        self.turnaround = Timing()
        self.feedback = Timing()
        self.backlog = self.peak_backlog = 0
        self.over_budget = self.feedback_over_budget = self.late = 0

    def waiting(self, count):
        self.backlog = count
        self.peak_backlog = max(count, self.peak_backlog)

    def accepted(self, inference_ms, turnaround_ms, lag_ms):
        self.dispatch_lag.add(lag_ms)
        self.inference.add(inference_ms)
        self.turnaround.add(turnaround_ms)
        self.over_budget += int(turnaround_ms > self.budget_ms)

    def previewed(self, feedback_ms):
        self.feedback.add(feedback_ms)
        self.feedback_over_budget += int(feedback_ms > self.budget_ms)

    def report(self):
        return dict(clock=self.clock, step_ms=round(self.budget_ms, 3),
                    inference=self.inference.report(), turnaround=self.turnaround.report(),
                    feedback=self.feedback.report(), dispatch_lag=self.dispatch_lag.report(),
                    over_budget=self.over_budget, feedback_over_budget=self.feedback_over_budget,
                    late_predictions=self.late, peak_backlog=self.peak_backlog)
