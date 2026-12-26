from conftest import flatten, node, number

from provenance_cua import render


def calculator():
    keys = [node("button", k) for k in ["7", "8", "9", "Multiply", "4", "5", "6", "Add", "Equals"]]
    win = node("window", "Calculator", kids=[node("text", "28,404"), node("group", kids=keys),
                                             node("button", "close window"), node("button", "zoom window", states=["disabled"])])
    return number(flatten(win))


def test_view_folds_keypad_into_one_line():
    nodes = calculator()
    v = render.view(nodes, "Calculator", text=True)
    lines = v.split("\n")
    assert lines[0] == 'Calculator · "Calculator"'
    assert lines[1] == 'e2 text "28,404"'
    assert lines[2].startswith("buttons: e4 7 · e5 8 · e6 9 · e7 Multiply")
    assert 'e14 button "zoom window" [disabled]' in v
    assert "group" not in v  # structure is not listed


def test_default_view_is_interactive_plus_a_text_count():
    v = render.view(calculator(), "Calculator")
    assert "28,404" not in v and v.endswith("(+1 texts: snapshot --text)")


def test_unnamed_buttons_are_left_out():
    win = node("window", "w", kids=[node("button", ""), node("button", "OK"), node("textarea", "")])
    v = render.view(number(flatten(win)), "App")
    assert "e2 " not in v and 'e3 button "OK"' in v and "e4 textarea" in v


def test_interactive_only_drops_text():
    v = render.view(calculator(), "Calculator", interactive=True)
    assert "28,404" not in v and "Multiply" in v


def test_rows_read_as_one_line_and_absorb_cells():
    row = node("row", kids=[node("cell", kids=[node("field", "draft.txt")]), node("cell", kids=[node("text", "3 KB")])])
    win = node("window", "f", kids=[node("outline", kids=[row])])
    nodes = number(flatten(win))
    v = render.view(nodes, "Finder")
    assert 'row "draft.txt · 3 KB"' in v
    assert "cell" not in v and "field" not in v


def test_duplicate_label_text_is_dropped():
    win = node("window", "w", kids=[node("checkbox", "Bold"), node("text", "Bold"), node("text", "Other")])
    v = render.view(number(flatten(win)), "App")
    assert v.count("Bold") == 1 and "Other" in v


def test_sheet_is_shown_alone():
    sheet = node("sheet", "Save", kids=[node("field", "Save As:", value="Untitled"), node("button", "Save")])
    win = node("window", "Doc", kids=[node("textarea", "body", value="hello"), sheet])
    v = render.view(number(flatten(win)), "TextEdit")
    assert v.split("\n")[0] == 'TextEdit · "Doc" · sheet e3 "Save"'
    assert "hello" not in v and '"Save As:" = "Untitled"' in v
    assert "snapshot --all" in v


def test_budget_summarises_the_rest_by_container():
    rows = [node("row", f"file number {i} with a long enough name") for i in range(200)]
    win = node("window", "big", kids=[node("table", "Files", kids=rows)])
    v = render.view(number(flatten(win)), "Finder", budget=600)
    assert len(v) < 900
    assert "more in e2 table \"Files\" (snapshot --root e2)" in v


def test_hidden_elements_are_counted_not_listed():
    win = node("window", "w", kids=[node("button", "Visible"), node("button", "Far", hidden=True)])
    v = render.view(number(flatten(win)), "App")
    assert "Far" not in v and "(+1 scrolled out: scroll, find)" in v


def test_compact_skeleton_previews_big_containers():
    rows = [node("row", f"item {i}") for i in range(20)]
    win = node("window", "w", kids=[node("button", "Back"), node("table", "Files", kids=rows)])
    v = render.view(number(flatten(win)), "App", compact=True)
    assert 'e3 table "Files" (20): item 0 · item 1' in v
    assert 'e2 button "Back"' in v
    assert "item 19" not in v


def test_goal_ranks_matches_only():
    win = node("window", "w", kids=[node("button", "Cancel"), node("field", "Save As:"), node("button", "Save")])
    v = render.view(number(flatten(win)), "App", goal="save button", top=1)
    assert v.split("\n")[1] == 'e4 button "Save"'


def test_caption_joins_the_run_it_names():
    win = node("window", "w", kids=[node("text", "Show scroll bars"), node("radio", "Auto"), node("radio", "When scrolling"),
                                    node("radio", "Always"), node("text", "42"), node("button", "a"), node("button", "b"),
                                    node("button", "c")])
    v = render.view(number(flatten(win)), "App", text=True)
    assert "Show scroll bars: radios: e3 Auto · e4 When scrolling · e5 Always" in v
    assert 'e6 text "42"' in v


def test_long_text_runs_are_cut_with_a_pointer():
    win = node("window", "w", kids=[node("text", f"line {i}") for i in range(30)])
    v = render.view(number(flatten(win)), "App")
    assert "more text lines (text --grep" in v and "line 29" not in v


def test_best_is_clear_or_ambiguous():
    a, b, c = node("button", "All Clear", ref="e1"), node("button", "Clear", ref="e2"), node("text", "Clear search", ref="e3")
    hit, _ = render.best("all clear", [a, b, c])
    assert hit is a
    hit, cands = render.best("clear", [b, c])
    assert hit is b
    hit, cands = render.best("item", [node("button", "Item one", ref="e5"), node("button", "Item two", ref="e6")])
    assert hit is None and len(cands) == 2


def test_score_handles_digit_groups_and_invisible_marks():
    n = node("text", "‎28,404", ref="e1")
    assert render.score("28404", n) >= 10


def test_diff_lines():
    before = {"e1": 'e1 text "0"', "e2": 'e2 button "7"', "e3": 'e3 button "Old"'}
    after = {"e1": 'e1 text "7"', "e2": 'e2 button "7"', "e4": 'e4 text "7"'}
    d = render.diff(before, after)
    assert d == ['+ e4 text "7"', '~ e1 text "7"', '- e3 button "Old"']
    assert render.diff(after, dict(after)) == []


def test_diff_ignores_identical_swaps_and_counts_many_removals():
    before = {f"e{i}": f'e{i} row "r{i}"' for i in range(10)}
    after = {"e100": 'e100 row "r0"'}
    d = render.diff(before, after)
    assert d == ['- 9 gone: r1, r2, r3 …']


def test_diff_folds_new_runs():
    nodes = [node("button", str(i), ref=f"e{i}") for i in range(5)]
    after = {n.ref: render.line(n) for n in nodes}
    d = render.diff({}, after, nodes=nodes)
    assert d == ["+ buttons: e0 0 · e1 1 · e2 2 · e3 3 · e4 4"]


def test_password_value_never_shown():
    from provenance_cua import tree
    n = tree.describe(None, {"AXRole": "AXTextField", "AXSubrole": "AXSecureTextField", "AXTitle": "Password",
                             "AXValue": "hunter2"})
    assert n.role == "password" and n.value == "•••"
    assert "hunter2" not in tree.text_of(n)
