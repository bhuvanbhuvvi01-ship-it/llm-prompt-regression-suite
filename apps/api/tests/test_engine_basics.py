"""Templating, token estimation, pricing/cost math, similarity and diffing."""

from decimal import Decimal

import pytest

from promptsuite.engine.diffing import line_diff, tokenize, unified_diff, word_diff
from promptsuite.engine.pricing import Pricing, cost_usd, default_pricing
from promptsuite.engine.similarity import cosine, lexical_similarity
from promptsuite.engine.templating import TemplateError, extract_variables, render, render_messages
from promptsuite.engine.tokens import MESSAGE_OVERHEAD_TOKENS, count_message_tokens, count_tokens


class TestTemplating:
    def test_extracts_variables_in_order_without_duplicates(self) -> None:
        assert extract_variables("Hi {{ name }}, {{topic}}", "{{name}} again {{ sla }}") == ["name", "topic", "sla"]

    def test_renders_values_of_any_type(self) -> None:
        out = render("{{a}}|{{b}}|{{c}}|{{d}}|{{e}}", {"a": "x", "b": 3, "c": True, "d": None, "e": {"k": [1, 2]}})
        assert out == 'x|3|true||{"k": [1, 2]}'

    def test_missing_variables_are_an_error(self) -> None:
        with pytest.raises(TemplateError, match="topic"):
            render("Hi {{name}} about {{topic}}", {"name": "Ana"})

    def test_escaped_braces_are_literal(self) -> None:
        assert render("Use {{{{name}} syntax for {{ x }}", {"x": "templates"}) == "Use {{name}} syntax for templates"
        assert extract_variables("{{{{literal}} {{ real }}") == ["real"]

    def test_render_messages_skips_blank_system(self) -> None:
        msgs = render_messages("  ", "Hello {{n}}", {"n": "Bo"})
        assert [(m.role, m.content) for m in msgs] == [("user", "Hello Bo")]
        msgs = render_messages("Sys {{n}}", "U", {"n": 1})
        assert [m.role for m in msgs] == ["system", "user"]


class TestTokens:
    def test_counts_words_punctuation_and_long_words(self) -> None:
        assert count_tokens("") == 0
        assert count_tokens("hi there!") == 4  # "there" has 5 chars: 2 tokens
        # "internationalization" (20 chars) = 1 + ceil(16/4) = 5 tokens
        assert count_tokens("internationalization") == 5

    def test_message_overhead(self) -> None:
        assert count_message_tokens(["hi", "there"]) == count_tokens("hi") + count_tokens("there") + 2 * MESSAGE_OVERHEAD_TOKENS + 2
        assert count_message_tokens([]) == 0


class TestPricing:
    def test_cost_math_per_million_tokens(self) -> None:
        pricing = Pricing(input_per_mtok=Decimal("0.15"), output_per_mtok=Decimal("0.60"))
        # 1,000 prompt tokens * 0.15/1M + 500 completion * 0.60/1M = 0.00015 + 0.0003
        assert cost_usd(pricing, 1000, 500) == Decimal("0.00045000")
        assert cost_usd(pricing, 0, 0) == Decimal(0)

    def test_rounds_half_up_to_1e8(self) -> None:
        pricing = Pricing(input_per_mtok=Decimal("0.005"), output_per_mtok=Decimal(0))
        assert cost_usd(pricing, 1, 0) == Decimal("0.00000001")  # 5e-9 rounds up

    def test_rejects_negative_tokens(self) -> None:
        with pytest.raises(ValueError):
            cost_usd(Pricing(), -1, 0)

    def test_default_pricing_exact_prefix_and_unknown(self) -> None:
        assert default_pricing("gpt-4o-mini").input_per_mtok == Decimal("0.15")
        assert default_pricing("gpt-4o-mini-2024-07-18").input_per_mtok == Decimal("0.15")  # longest prefix wins
        assert default_pricing("gpt-4o-2024-08-06").input_per_mtok == Decimal("2.50")
        assert default_pricing("mystery-model") == Pricing()


class TestSimilarity:
    def test_identical_and_disjoint(self) -> None:
        assert lexical_similarity("same text", "same text") == 1.0
        assert lexical_similarity("apples and pears", "quantum chromodynamics") < 0.2

    def test_paraphrase_scores_higher_than_unrelated(self) -> None:
        ref = "Thanks for contacting us about your refund, we will reply within 24 hours."
        para = "Thank you for reaching out regarding the refund; expect a reply within 24 hours."
        unrelated = "The weather in Lisbon is sunny today."
        assert lexical_similarity(para, ref) > lexical_similarity(unrelated, ref) + 0.3

    def test_cosine(self) -> None:
        assert cosine([1, 0], [1, 0]) == 1.0
        assert cosine([1, 0], [0, 1]) == 0.0
        assert cosine([0, 0], [1, 1]) == 0.0
        with pytest.raises(ValueError):
            cosine([1], [1, 2])


class TestDiffing:
    def test_tokenize_keeps_whitespace(self) -> None:
        assert "".join(tokenize("a  b,\nc")) == "a  b,\nc"

    def test_word_diff_ops_reconstruct_both_sides(self) -> None:
        left, right = "The label is billing today.", "The label is shipping today!"
        d = word_diff(left, right)
        assert "".join(o.text for o in d.ops if o.op != "insert") == left
        assert "".join(o.text for o in d.ops if o.op != "delete") == right
        assert [o.op for o in d.ops] == ["equal", "delete", "insert", "equal", "delete", "insert"]
        assert d.inserted_words == 2 and d.deleted_words == 2
        assert not d.identical and 0 < d.similarity < 1

    def test_identical_and_empty(self) -> None:
        assert word_diff("same", "same").identical
        d = word_diff("", "new words")
        assert d.ops[0].op == "insert" and d.inserted_words == 2

    def test_adjacent_ops_are_merged(self) -> None:
        d = word_diff("a b c", "x y z")
        assert [o.op for o in d.ops] == ["delete", "insert"]

    def test_line_diff_numbers_lines_and_highlights_words(self) -> None:
        a = "Labels: billing, technical, shipping\nRespond with the label."
        b = "Labels: billing, technical\nRespond with the label.\nNever add commentary."
        lines = line_diff(a, b)
        assert [(x.op, x.left_no, x.right_no) for x in lines] == [
            ("delete", 1, None),
            ("insert", None, 1),
            ("equal", 2, 2),
            ("insert", None, 3),
        ]
        removed = lines[0].words
        assert removed is not None and any(o.op == "delete" and "shipping" in o.text for o in removed)
        assert lines[3].words is None  # pure insertion has nothing to pair with

    def test_unified_diff(self) -> None:
        out = unified_diff("a\nb\n", "a\nc\n", "v1", "v2")
        assert "--- v1" in out and "-b" in out and "+c" in out
