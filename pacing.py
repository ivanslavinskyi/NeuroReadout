"""Small process-local gates; the pipeline OS lock provides single-host ownership."""
import threading
import time


class StartGate:
    """Space request starts across threads without holding a database transaction."""
    def __init__(self, interval):
        if interval < 0:
            raise ValueError('Request interval must be nonnegative')
        self.interval = interval
        self.lock = threading.Lock()
        self.last_start = None

    def wait(self):
        with self.lock:
            if self.last_start is not None:
                time.sleep(max(0, self.last_start + self.interval - time.monotonic()))
            self.last_start = time.monotonic()


# Keep source retrieval conservative even when 32 model requests run in parallel.
# Batch prefetch provides throughput; missing-record fallbacks share this gate.
SOURCE_GATES = {'PubMed': StartGate(1.0), 'arXiv': StartGate(3.0)}
