from collections import deque
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from numba import njit


@njit(nogil=True, cache=True)
def count_states(text, prefix, roots, offsets, labels, targets, failures):
    visits = np.zeros(len(failures), dtype=np.int32)
    state = 0
    for i, cp in enumerate(text):
        while state:
            lo, hi = offsets[state], offsets[state + 1]
            end = hi
            while lo < hi:
                mid = (lo + hi) // 2
                if labels[mid] < cp:
                    lo = mid + 1
                else:
                    hi = mid
            if lo < end and labels[lo] == cp:
                state = targets[lo]
                break
            state = failures[state]
        else:
            state = roots[cp] if cp < len(roots) else 0
        if i >= prefix:
            visits[state] += 1
    return visits


class CorpusMatcher:
    """Count all overlapping words by propagating state visits to suffixes once."""

    def __init__(self, words):
        edges = [{}]
        self.terminals = {}
        for word in words:
            state = 0
            for cp in map(ord, word):
                if cp not in edges[state]:
                    edges[state][cp] = len(edges)
                    edges.append({})
                state = edges[state][cp]
            self.terminals[word] = state
        self.overlap = max(map(len, self.terminals)) - 1
        roots = np.zeros(max(edges[0]) + 1, dtype=np.int32)
        failures = np.zeros(len(edges), dtype=np.int32)
        queue = deque(edges[0].values())
        self.order = []
        while queue:
            parent = queue.popleft()
            self.order.append(parent)
            for cp, child in edges[parent].items():
                fallback = failures[parent]
                while fallback and cp not in edges[fallback]:
                    fallback = failures[fallback]
                failures[child] = edges[fallback].get(cp, 0)
                queue.append(child)
        offsets = [0]
        labels, targets = [], []
        for row in edges:
            for cp, target in sorted(row.items()):
                labels.append(cp)
                targets.append(target)
            offsets.append(len(labels))
        for cp, target in edges[0].items():
            roots[cp] = target
        self.tables = (roots, *(np.array(x, dtype=np.int32) for x in (offsets, labels, targets)), failures)

    def scan(self, stream, frequencies, workers=6):
        pending = deque()
        total = np.zeros(len(self.tables[-1]), dtype=np.int64)
        count = 0
        tail = ""
        with ThreadPoolExecutor(max_workers=workers) as pool:
            while chunk := stream.read(1 << 21):
                count += len(chunk)
                combined = tail + chunk
                data = np.frombuffer(combined.encode("utf-32-le"), dtype="<u4")
                pending.append(pool.submit(count_states, data, len(tail), *self.tables))
                tail = combined[-self.overlap:] if self.overlap else ""
                if len(pending) >= workers:
                    total += pending.popleft().result()
            for future in pending:
                total += future.result()
        for node in reversed(self.order):
            total[self.tables[-1][node]] += total[node]
        frequencies.update({word: int(total[node]) for word, node in self.terminals.items() if total[node]})
        return count
