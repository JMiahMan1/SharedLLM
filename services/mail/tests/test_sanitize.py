"""The sanitizer: scripts, trackers and unsafe markup never reach the reader."""

from __future__ import annotations

from services.mail.sanitize import html_to_text, sanitize_html


def test_script_tag_and_its_payload_are_dropped():
    cleaned = sanitize_html("<p>hi</p><script>alert('x')</script>")
    assert "hi" in cleaned
    assert "script" not in cleaned
    assert "alert" not in cleaned


def test_style_and_iframe_are_dropped():
    cleaned = sanitize_html('<style>p{color:red}</style><iframe src="https://evil.invalid"></iframe><p>ok</p>')
    assert "color:red" not in cleaned
    assert "evil.invalid" not in cleaned
    assert "<iframe" not in cleaned
    assert "ok" in cleaned


def test_event_handlers_and_style_attributes_are_stripped():
    cleaned = sanitize_html('<p onclick="steal()" style="color:red" onerror="x()">hello</p>')
    assert "onclick" not in cleaned
    assert "onerror" not in cleaned
    assert "style" not in cleaned
    assert "hello" in cleaned


def test_javascript_and_data_urls_are_removed():
    cleaned = sanitize_html('<a href="javascript:alert(1)">click</a><a href="data:text/html,evil">d</a>')
    assert "javascript:" not in cleaned
    assert "data:" not in cleaned


def test_broken_scheme_spelling_is_still_blocked():
    cleaned = sanitize_html('<a href="java\tscript:alert(1)">click</a>')
    assert "alert" not in cleaned


def test_safe_links_and_images_are_kept():
    cleaned = sanitize_html(
        '<a href="https://example.invalid/page" target="_blank">read</a>'
        '<img src="https://images.example.invalid/cat.jpg" alt="cat" width="400" height="300">'
    )
    assert 'href="https://example.invalid/page"' in cleaned
    assert 'rel="noopener noreferrer"' in cleaned
    assert 'src="https://images.example.invalid/cat.jpg"' in cleaned
    assert 'alt="cat"' in cleaned
    assert "target" not in cleaned


def test_tracking_pixels_are_dropped():
    one_pixel = '<img src="https://track.example.invalid/o.gif" width="1" height="1" alt="">'
    two_pixel = '<img src="https://track.example.invalid/o.gif" width="0" height="2" alt="">'
    real_picture = '<img src="https://pics.example.invalid/dog.jpg" width="600" height="400" alt="dog">'
    cleaned = sanitize_html(f"{one_pixel}{two_pixel}{real_picture}")
    assert "track.example.invalid" not in cleaned
    assert "pics.example.invalid" in cleaned


def test_forms_and_inputs_are_dropped():
    cleaned = sanitize_html('<form action="https://phish.invalid"><input type="password"><button>Send</button></form><p>kept</p>')
    assert "<form" not in cleaned
    assert "input" not in cleaned
    assert "phish.invalid" not in cleaned
    assert "kept" in cleaned


def test_comments_are_stripped():
    cleaned = sanitize_html("<!--[if gte mso 9]><word:docprops></word:docprops><![endif]--><p>body</p>")
    assert "word:docprops" not in cleaned
    assert "body" in cleaned


def test_malformed_end_tags_do_not_escalate():
    cleaned = sanitize_html("<p>one</p></td></tr></table><p>two</p>")
    assert "one" in cleaned
    assert "two" in cleaned


def test_ordinary_formatting_survives():
    cleaned = sanitize_html("<h2>Menu</h2><ul><li><strong>tea</strong></li><li><em>coffee</em></li></ul>")
    assert "<h2>Menu</h2>" in cleaned
    assert "<strong>tea</strong>" in cleaned
    assert "<em>coffee</em>" in cleaned


def test_entities_are_preserved_as_text():
    cleaned = sanitize_html("<p>Cost: 5 &amp; up &lt;today&gt;</p>")
    assert "Cost: 5 &amp; up &lt;today&gt;" in cleaned


def test_unclosed_tags_are_closed_innermost_first():
    cleaned = sanitize_html("<p><b>hello")
    assert cleaned == "<p><b>hello</b></p>"


def test_unclosed_tags_do_not_leak_into_later_markup():
    cleaned = sanitize_html("<div><span>text")
    assert cleaned == "<div><span>text</span></div>"


def test_empty_href_is_never_emitted():
    cleaned = sanitize_html('<a href="">click</a> <a href="   ">x</a>')
    assert "href" not in cleaned
    assert "click" in cleaned


def test_img_src_accepts_only_http_and_https():
    cleaned = sanitize_html(
        '<img src="mailto:casey@example.invalid" alt="m">'
        '<img src="https://images.example.invalid/cat.jpg" alt="cat" width="300" height="200">'
    )
    assert "mailto:" not in cleaned
    assert cleaned.count("<img") == 1, "only the http(s) image survives"
    assert 'src="https://images.example.invalid/cat.jpg"' in cleaned


def test_mailto_links_are_still_allowed():
    cleaned = sanitize_html('<a href="mailto:casey@example.invalid">write</a>')
    assert 'href="mailto:casey@example.invalid"' in cleaned


def test_text_only_tags_become_text():
    cleaned = sanitize_html("plain words <center>here</center>")
    assert "plain words" in cleaned
    assert "here" in cleaned


def test_html_to_text_strips_markup_and_scripts():
    text = html_to_text("<div>Hello<br>World</div><script>bad()</script><style>x</style><p>The end</p>")
    assert "Hello" in text and "World" in text and "The end" in text
    assert "bad()" not in text
    assert "<" not in text


def test_html_to_text_of_clean_html_body():
    text = html_to_text("<p>Dear family,</p><p>Dinner at <b>six</b>.</p>")
    assert text == "Dear family,\nDinner at six."


def test_empty_inputs_are_empty():
    assert sanitize_html("") == ""
    assert html_to_text("") == ""
