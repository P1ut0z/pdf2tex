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

    def test_rich_math_and_structured_blocks(self):
        from pdf2tex.semantic.latex import tex_rich

        self.assertEqual(tex_rich("100% & $F_{N1}$"), r"100\% \& $F_{N1}$")
        document = Document(
            source="demo.pdf",
            pages=[Page(1, 595, 842, 1, [
                Block("question", (0, 30, 300, 50), "求 $F=\\frac{1}{2}mg$", meta={"number": 1}),
                Block("formula", (0, 60, 200, 80), "", meta={"latex": "a^2+b^2=c^2"}),
                Block("table", (0, 90, 300, 140), "", meta={"rows": [["物理量", "数值"], ["$v$", "10 m/s"]]}),
                Block("figure", (0, 150, 150, 250), "", meta={"image": "assets/fig-p1-1.png", "caption": "示意图"}),
            ])],
        )
        tex = generate_latex(document)
        self.assertIn(r"$F=\frac{1}{2}mg$", tex)
        self.assertIn(r"\[ a^2+b^2=c^2 \]", tex)
        self.assertIn(r"\begin{tabular}", tex)
        self.assertIn(r"物理量 & 数值 \\ \hline", tex)
        self.assertIn(r"\includegraphics[width=0.42\linewidth", tex)
        self.assertIn("示意图", tex)

    def test_extract_json_repairs_latex_backslashes(self):
        from pdf2tex.llm import extract_json

        raw = '{"text": "$F_{\\text{N}}$ 与 $\\frac{1}{2}$"}'
        parsed = extract_json(raw)
        self.assertIn(r"\text{N}", parsed["text"])
        self.assertIn(r"\frac{1}{2}", parsed["text"])
        # Raw unescaped LaTeX commands must not turn into tab/form-feed characters.
        raw_bad = '{"text": "$F_{\\text{N}} + \\frac{1}{2}$"}'
        parsed_bad = extract_json(raw_bad)
        self.assertNotIn("\t", parsed_bad["text"])
        self.assertIn(r"\text{N}", parsed_bad["text"])
        self.assertIn(r"\frac{1}{2}", parsed_bad["text"])

    def test_llm_config_precedence(self):
        import os
        from unittest import mock
        from pdf2tex.llm import resolve_config

        settings = {"llm_base_url": "http://saved/v1", "llm_api_key": "saved-key", "llm_model": "saved-model"}
        with mock.patch.dict(os.environ, {"PDF2TEX_LLM_MODEL": "env-model"}, clear=False):
            config = resolve_config(api_key="flag-key", settings=settings)
        self.assertEqual(config.base_url, "http://saved/v1")
        self.assertEqual(config.api_key, "flag-key")
        self.assertEqual(config.model, "env-model")
        self.assertTrue(config.endpoint().endswith("/chat/completions"))

    def test_deepseek_official_multimodal_and_thinking_disabled(self):
        from unittest import mock
        from pdf2tex.llm import LLMClient, LLMConfig

        config = LLMConfig(base_url="https://api.deepseek.com/v1", api_key="sk-test", model="deepseek-flash")
        self.assertTrue(config.is_deepseek_official())

        client = LLMClient(config)
        self.assertTrue(client.vision_supported)
        captured = {}

        def fake_post(payload):
            captured.update(payload)
            return {"choices": [{"message": {"content": '{"blocks": []}'}}], "usage": {"total_tokens": 10}}

        with mock.patch.object(client, "_post", side_effect=fake_post):
            messages = [
                {"role": "system", "content": "json"},
                {"role": "user", "content": [
                    {"type": "text", "text": "hello"},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAA"}},
                ]},
            ]
            reply = client.chat(messages, json_mode=True)
        self.assertEqual(reply, '{"blocks": []}')
        self.assertNotIn("chat_template_kwargs", captured)
        self.assertEqual(captured["thinking"], {"type": "disabled"})
        self.assertEqual(captured["response_format"], {"type": "json_object"})
        self.assertIsInstance(captured["messages"][1]["content"], list)

    def test_reasoning_length_limit_retries_with_higher_max_tokens(self):
        from unittest import mock
        from pdf2tex.llm import LLMClient, LLMConfig

        config = LLMConfig(base_url="https://api.deepseek.com/v1", api_key="sk-test", model="deepseek-flash")
        client = LLMClient(config)
        seen_max_tokens = []

        def fake_post(payload):
            seen_max_tokens.append(payload["max_tokens"])
            if len(seen_max_tokens) == 1:
                return {"choices": [{"finish_reason": "length", "message": {"content": "", "reasoning_content": "thinking..."}}]}
            return {"choices": [{"finish_reason": "stop", "message": {"content": '{"ok": true}'}}]}

        with mock.patch.object(client, "_post", side_effect=fake_post):
            reply = client.chat_json([{"role": "user", "content": "hi"}])
        self.assertEqual(reply, {"ok": True})
        self.assertEqual(len(seen_max_tokens), 2)
        self.assertGreater(seen_max_tokens[1], seen_max_tokens[0])

    def test_vision_400_falls_back_to_text_only(self):
        import io
        import urllib.error
        from unittest import mock
        from pdf2tex.llm import LLMClient, LLMConfig

        config = LLMConfig(base_url="http://example.local/v1", api_key="sk-test", model="text-only-model")
        client = LLMClient(config)
        self.assertTrue(client.vision_supported)
        seen_payloads = []

        def fake_post(payload):
            seen_payloads.append(dict(payload))
            if "chat_template_kwargs" in payload or isinstance(payload["messages"][0]["content"], list):
                raise urllib.error.HTTPError(
                    config.endpoint(), 400, "Bad Request", {}, io.BytesIO(b"image_url unsupported")
                )
            return {"choices": [{"message": {"content": "ok"}}], "usage": {}}

        with mock.patch.object(client, "_post", side_effect=fake_post):
            reply = client.chat([
                {"role": "user", "content": [
                    {"type": "text", "text": "ocr text"},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAA"}},
                ]},
            ])
        self.assertEqual(reply, "ok")
        self.assertFalse(client.vision_supported)
        self.assertEqual(seen_payloads[-1]["messages"][0]["content"], "ocr text")

    def test_tex_rich_cleans_cjk_punctuation_and_math(self):
        from pdf2tex.semantic.latex import tex_rich

        self.assertEqual(tex_rich("如图,小球在 $A 、 B$ 之间,速度 $10 \\mathrm{~m} / \\mathrm{s}^{2}$。"),
                         r"如图，小球在 $A$、$B$ 之间，速度 $10 \,\mathrm{m}/\mathrm{s}^{2}$。")
        # Pure ASCII numbers/ratios remain untouched.
        self.assertEqual(tex_rich("value: 1,000"), "value: 1,000")

    def test_choices_environment_groups_consecutive_options(self):
        document = Document(
            source="demo.pdf",
            pages=[Page(1, 595, 842, 1, [
                Block("question", (0, 30, 300, 50), "下列说法正确的是", meta={"number": 1}),
                Block("option", (0, 60, 80, 74), "1 N", meta={"label": "A"}),
                Block("option", (90, 60, 170, 74), "3 N", meta={"label": "B"}),
                Block("option", (180, 60, 260, 74), "5 N", meta={"label": "C"}),
                Block("option", (270, 60, 350, 74), "10 N", meta={"label": "D"}),
            ])],
        )
        tex = generate_latex(document)
        self.assertIn(r"\begin{choices}", tex)
        self.assertIn(r"\option{A}{1 N}", tex)
        self.assertIn(r"\end{choices}", tex)

    def test_sanitize_caption_drops_fabricated_and_keeps_printed(self):
        from pdf2tex.semantic.llm_analyze import _sanitize_caption

        lines = [Line("图甲所示为烤肠机", (0, 0, 100, 14), 0.99, "ocr"), Line("甲", (10, 50, 20, 64), 0.99, "ocr")]
        self.assertEqual(_sanitize_caption("老虎车示意图", lines), "")
        self.assertEqual(_sanitize_caption("题7配图", lines), "")
        self.assertEqual(_sanitize_caption("题9配图(甲、乙)", lines), "")
        self.assertEqual(_sanitize_caption("甲", lines), "甲")


if __name__ == "__main__":
    unittest.main()
