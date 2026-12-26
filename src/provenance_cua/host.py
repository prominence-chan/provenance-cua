"""Runs the engine on the main thread. Requests arrive from other threads (socket clients, MCP stdin); between
requests the main run loop is pumped so AppKit's view of running apps and the frontmost app stays current."""
import queue
import threading
import time


class Host:
    def __init__(self, idle_exit=None):
        from AppKit import NSApplication
        NSApplication.sharedApplication()  # window server connection (capture, events)
        from .engine import Engine
        self.engine = Engine()
        self.q = queue.Queue()
        self.stopping = False
        self.idle_exit = idle_exit
        self.last = time.monotonic()

    def submit(self, argv, session="default"):
        """From any thread: run a command on the main thread and wait for (text, code)."""
        done = threading.Event()
        box = {}
        self.q.put((argv, session, box, done))
        done.wait()
        return box["out"], box["code"]

    def stop(self):
        self.stopping = True

    def loop(self):
        from Foundation import NSDate, NSRunLoop
        rl = NSRunLoop.currentRunLoop()
        while not self.stopping:
            try:
                argv, session, box, done = self.q.get(timeout=0.05)
            except queue.Empty:
                rl.runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.01))
                if self.idle_exit and time.monotonic() - self.last > self.idle_exit:
                    break
                continue
            rl.runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.002))
            try:
                box["out"], box["code"] = self.engine.run(argv, session)
            except Exception as e:  # never let one request take the host down
                box["out"], box["code"] = f"error: {type(e).__name__}: {e}", 1
            self.last = time.monotonic()
            done.set()
