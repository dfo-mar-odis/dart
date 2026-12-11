from io import BytesIO
from typing import Sequence

import pandas as pd


class AbstractFileParser:
    content: BytesIO = None
    selected_tab: int = -1  # -1 if this is a plain text file like .dat or .csv

    def get_tab_names(self) -> Sequence[str] | None:
        raise NotImplementedError

    def get_column_names(self, line: int, selected_tab: int = -1) -> Sequence[str]:
        """
        Get the data on a specific row of a file.
        :param line: The row number to retrieve (1-based index).
        :param selected_tab: The tab number to retrieve if used by the parser.
        :return: A list of cell values in the specified row.
        """
        raise NotImplementedError

    def find_header_line(self, selected_tab: int = -1) -> tuple[int, Sequence[str]]:
        raise NotImplementedError

    def _is_header_row(self, row) -> bool:
        # A heuristic to determine if a row is a header row
        if not row:
            return False
        # Check if the row has a significant number of non-empty text cells
        text_count = sum(1 for cell in row if isinstance(cell, str) and cell.strip())

        # To be a header all columns must be instances of text, even if they're just blank. If the cell count is
        # less than the text_count then the row may contain floats, ints, or formulas.
        if text_count < len(row):
            return False

        # Check if the row has a reasonable number of columns (e.g., > 3)
        return text_count > len(row) / 2 and len(row) > 3

    def get_dataframe(self, header, selected_tab: int = -1) -> pd.DataFrame:
        raise NotImplementedError

    def __init__(self, content: BytesIO | bytes):
        # Accept an already open file-like object or raw bytes
        if hasattr(content, "read"):
            try:
                content.seek(0)
            except Exception:
                pass
            self.content = content  # keep stream
        else:
            # content is bytes -> keep as bytes (some modules expect bytes)
            self.content = content