"""Aho–Corasick multi-pattern matching with failure and output links."""

from collections import deque
from collections.abc import Iterable, Iterator


class AhoCorasick:
    def __init__(self, terms: Iterable[str]) -> None:
        self.transitions: list[dict[str, int]] = [{}]
        self.failure = [0]
        self.output: list[str] = [""]
        self.suffix = [0]
        self.direct_outputs: list[list[str]] = [[]]
        for term in terms:
            node = 0
            for char in term:
                children = self.transitions[node]
                if char not in children:
                    children[char] = len(self.transitions)
                    self.transitions.append({})
                    self.failure.append(0)
                    self.output.append("")
                    self.suffix.append(0)
                    self.direct_outputs.append([])
                node = children[char]
            self.direct_outputs[node].append(term)
            if not self.output[node]:
                self.output[node] = term

        queue = deque(self.transitions[0].values())
        while queue:
            node = queue.popleft()
            for char, child in self.transitions[node].items():
                fallback = self.failure[node]
                while fallback and char not in self.transitions[fallback]:
                    fallback = self.failure[fallback]
                target = self.transitions[fallback].get(char, 0)
                self.failure[child] = target
                self.suffix[child] = target if self.output[target] else self.suffix[target]
                queue.append(child)
        self.output_links = [0] * len(self.transitions)
        for node in range(len(self.transitions)):
            fallback = self.failure[node]
            self.output_links[node] = fallback if self.direct_outputs[fallback] else self.output_links[fallback]

    def matches(self, text: str) -> Iterator[tuple[int, int, str]]:
        node = 0
        for end, char in enumerate(text, 1):
            while node and char not in self.transitions[node]:
                node = self.failure[node]
            node = self.transitions[node].get(char, 0)
            for term in self.direct_outputs[node]:
                yield end - len(term), end, term
            suffix = self.output_links[node]
            while suffix:
                for term in self.direct_outputs[suffix]:
                    yield end - len(term), end, term
                suffix = self.output_links[suffix]
