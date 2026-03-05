from __future__ import annotations

import re
from html.parser import HTMLParser


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._parts = []

    def handle_data(self, data: str):
        self._parts.append(data)

    def get_text(self) -> str:
        return "".join(self._parts)


def html_to_text(html: str) -> str:
    if not html:
        return ""
    parser = _TextExtractor()
    parser.feed(html)
    return re.sub(r"\s+", " ", parser.get_text()).strip()


def extract_samples_from_html(html: str):
    if not html:
        return [], []
    pre_blocks = re.findall(r"<pre>(.*?)</pre>", html, re.DOTALL | re.IGNORECASE)
    inputs = []
    outputs = []
    for block in pre_blocks:
        text = html_to_text(block)
        in_match = re.search(
            r"Input\s*:(.*?)(?:Output|Explanation|$)", text, re.DOTALL | re.IGNORECASE
        )
        out_match = re.search(
            r"Output\s*:(.*?)(?:Explanation|$)", text, re.DOTALL | re.IGNORECASE
        )
        if in_match:
            inputs.append(in_match.group(1).strip())
        if out_match:
            outputs.append(out_match.group(1).strip())
    return inputs, outputs


def extract_constraints_from_html(html: str) -> str:
    if not html:
        return ""
    constraint_match = re.search(
        r"Constraints\s*:?\s*</?(strong|p)>(.*?)</ul>",
        html,
        re.DOTALL | re.IGNORECASE,
    )
    if constraint_match:
        return html_to_text(constraint_match.group(2)).strip()
    return ""


def extract_plain_description(html: str) -> str:
    text = html_to_text(html)
    text = re.sub(r" {2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()