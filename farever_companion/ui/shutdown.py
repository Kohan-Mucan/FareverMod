"""What happens when the window closes: save the run in progress, stop.

Split out of `control_panel.py` because SHUTDOWN is its own concern and the
host file has an 840-line budget (`tests/test_ui_utils.py::
test_ui_file_under_line_budget`). Nothing here is window construction or a
page; it is the ordered teardown, and the order is the whole point - see
`ShutdownMixin.closeEvent`.

Every method here is best-effort and swallows its exceptions. Shutdown is the
one place in the app where a raise strands the window and takes the process
with it, so a failure to write a log must never be the reason the app will
not close.
"""
from __future__ import annotations


class ShutdownMixin:
    """`closeEvent` and the two things it has to save before it stops anything.

    Mixed into `ControlPanel`; it reaches `self` for the log buffer, the
    tracker, the drain worker and the detach controller, all of which the host
    owns.
    """

    def _flush_dps_on_close(self) -> None:
        """Persist the fight that was in progress when the app was closed.

        Called from `closeEvent` BEFORE the capture drain stops, because the
        moment the drain stops is the moment the last event is gone.

        Every persist trigger the tracker owns is a fight ENDING (a kill, a
        wipe, the boss engaging, a manual Reset), so a fight still running when
        the user quits had never reached disk: close the app mid-pull and that
        damage was simply gone when it came back up. `archive_current_encounter`
        picks the right session (dummy, then boss, then trash), deep-copies it,
        and skips a session with no damage - so this cannot duplicate a
        finished fight or invent one out of an idle meter.
        """
        try:
            tracker = getattr(getattr(self, "model", None), "dps", None)
            archive = getattr(tracker, "archive_current_encounter", None)
            if callable(archive):
                archive("App Closed")
        except Exception:
            pass

    def closeEvent(self, e):
        """Ordered teardown. The ORDER is the contract, not the steps.

        1. A last log line, while the workers are still alive to have written
           the tail the dev crash log flushes.
        2. Archive the fight in progress - before the drain stops, because that
           is when the last event is gone. Labelled "App Closed" rather than a
           boss outcome: the fight did not conclude and the archive must not
           claim it did.
        3. Only then stop the drain, the periodic timers, the update workers
           and the server probe, and detach from the game.

        The Activity Log is deliberately NOT written to disk here. It lives
        in RAM for the Activity Log page, and dumping it to
        ``moddata/activity_log.txt`` on every quit was a per-session disk
        write nobody asked for - shutdown should not touch the disk it does
        not have to.
        """
        try:
            self.log("shutdown")
        except Exception:
            pass
        self._flush_dps_on_close()
        try:
            self._stop_dps_drain()
        except Exception:
            pass
        # Close means SHUT DOWN (detach() below stops reading the game), so
        # every periodic driver goes quiet here too — the attach watcher that
        # otherwise keeps looking for the game, plus the memory/pre-warm
        # timers. See MemoryReclaimerMixin.stop_periodic_timers.
        self.stop_periodic_timers()
        for attr in ("_update_check_worker",):
            worker = getattr(self, attr, None)
            if worker is not None:
                try:
                    if hasattr(worker, "stop"):
                        worker.stop(800)
                    else:
                        worker.requestInterruption()
                        worker.quit()
                        worker.wait(800)
                except Exception:
                    pass
                setattr(self, attr, None)
        try:
            self._server_cleanup()
        except Exception:
            pass
        self.detach()
        super().closeEvent(e)
