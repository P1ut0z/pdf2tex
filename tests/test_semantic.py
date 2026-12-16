import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pdf2tex.semantic.ir import Block, Document, Line, Page
from pdf2tex.semantic.latex import generate_latex
from pdf2tex.semantic.layout import segment_column, sort_reading_order, split_option_line


class SemanticTests(unittest.TestCase):
    def test_ir_roundtrip(self):
        document = Document(
            source="demo.pdf",
            pages=[Page(1, 595, 842, 1, [Block("title", (10, 20, 200, 36), "测试试卷", [Line("测试试卷", (10, 20, 200, 36))])])],
            meta={"engine": "test"},
        )
        with TemporaryDirectory() as temp:
            path = Path(temp) / "document.json"
            document.save(path)
            loaded = Document.load(path)
        self.assertEqual(loaded.pages[0].blocks[0].text, "测试试卷")
        self.assertEqual(loaded.pages[0].blocks[0].lines[0].bbox, (10, 20, 200, 36))

    def test_split_inline_options(self):
        line = Line("[C] F增大 [D] F减小", (10, 10, 210, 24), 0.99, "ocr")
        options = split_option_line(line)
        self.assertEqual([label for label, _ in options], ["C", "D"])
        self.assertEqual(options[0][1].text, "F增大")
        self.assertEqual(options[1][1].text, "F减小")

    def test_reading_order_same_row(self):
        left = Line("A", (10, 10, 50, 22), 0.9, "ocr")
        right = Line("B", (60, 9.5, 100, 22), 0.9, "ocr")
        ordered = sort_reading_order([right, left])
        self.assertEqual([line.text for line in ordered], ["A", "B"])

    def test_segment_question_options(self):
        lines = [
            Line("一、选择题", (50, 50, 200, 64), 0.99, "ocr"),
            Line("1.下列说法正确的是", (50, 80, 300, 94), 0.99, "ocr"),
            Line("A.甲", (70, 100, 120, 114), 0.99, "ocr"),
            Line("B.乙", (70, 118, 120, 132), 0.99, "ocr"),
            Line("2.下一题", (50, 150, 200, 164), 0.99, "ocr"),
        ]
        state = {"in_questions": False, "last_question": None}
        blocks = segment_column(lines, 1, 595, 842, 0, (0, 595), state)
        self.assertEqual([block.type for block in blocks], ["section", "question", "option", "option", "question"])
        self.assertEqual(blocks[1].meta["number"], 1)
        self.assertEqual([block.meta["label"] for block in blocks[2:4]], ["A", "B"])
        self.assertEqual(blocks[4].meta["number"], 2)

    def test_latex_generation(self):
        document = Document(
            source="demo.pdf",
            pages=[Page(1, 595, 842, 1, [
                Block("title", (0, 0, 100, 20), "测试试卷"),
                Block("section", (0, 30, 100, 44), "一、选择题"),
                Block("question", (0, 50, 100, 64), "1+1等于", meta={"number": 1}),
                Block("option", (0, 70, 100, 84), "2", meta={"label": "A"}),
            ])],
        )
        tex = generate_latex(document)
        self.assertIn(r"\doctitle{测试试卷}", tex)
        self.assertIn(r"\question{1}{1+1等于}", tex)
        self.assertIn(r"\option{A}{2}", tex)


if __name__ == "__main__":
    unittest.main()
