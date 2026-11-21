"""Builds a small ZIM file that mimics current mwoffliner Wikipedia output, for the tests."""
from libzim.writer import Creator, Hint, Item, StringProvider


PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


class It(Item):
    def __init__(self, path, title, mime, content, front=True):
        super().__init__()
        self.p, self.t, self.m, self.c, self.f = path, title, mime, content, front

    def get_path(self): return self.p
    def get_title(self): return self.t
    def get_mimetype(self): return self.m
    def get_contentprovider(self): return StringProvider(self.c)
    def get_hints(self): return {Hint.FRONT_ARTICLE: self.f, Hint.COMPRESS: True}


def page(title, body, prefix=""):
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{title}</title>
<link href="{prefix}style.css" rel="stylesheet" type="text/css"></head>
<body class="mediawiki"><div id="mw-content-text"><div class="mw-parser-output">
<h1 class="section-heading">{title}</h1>{body}</div></div></body></html>"""


ADA = page("Ada Lovelace", """
<section data-mw-section-id="0">
<div class="hatnote">"Lovelace" redirects here. For other uses, see Lovelace (disambiguation).</div>
<style>.mw-parser-output .infobox{float:right}</style>
<table class="infobox biography vcard"><tbody>
<tr><th colspan="2" class="infobox-above">The Countess of Lovelace</th></tr>
<tr><td colspan="2" class="infobox-image"><img src="ada.png" alt=""><div class="infobox-caption">Portrait, 1840</div></td></tr>
<tr><th scope="row" class="infobox-label">Born</th><td class="infobox-data">Augusta Ada Byron<br>10 December 1815<br>London, England</td></tr>
<tr><th scope="row" class="infobox-label">Died</th><td class="infobox-data">27 November 1852 (aged 36)<br>Marylebone, London</td></tr>
<tr><th scope="row" class="infobox-label">Known for</th><td class="infobox-data"><ul><li>Mathematics</li><li>Computing</li></ul></td></tr>
<tr><th colspan="2">Signature</th></tr>
</tbody></table>
<p><b>Augusta Ada King, Countess of Lovelace</b> (<i>n&eacute;e</i> <b>Byron</b>; 10 December 1815 &ndash; 27 November 1852) was an English mathematician<sup class="reference"><a href="#cite_note-1">[1]</a></sup> and writer, chiefly known for her work on <a href="Charles_Babbage">Charles Babbage</a>'s proposed mechanical general-purpose computer, the <a href="Analytical_Engine">Analytical Engine</a>. She was the first to recognise that the machine had applications beyond pure calculation.</p>
<p>Lovelace is often regarded as the first computer programmer because of an algorithm for computing Bernoulli numbers that she published in 1843.</p>
</section>
<section data-mw-section-id="1"><div class="mw-heading mw-heading2"><h2 id="Biography">Biography</h2><span class="mw-editsection">[edit]</span></div>
<section data-mw-section-id="2"><div class="mw-heading mw-heading3"><h3 id="Childhood">Childhood</h3></div>
<p>Lord Byron expected his child to be a "glorious boy" and was disappointed when Lady Byron gave birth to a girl.</p>
<ul><li>Taught mathematics by tutors<ul><li>Including Augustus De Morgan</li></ul></li><li>Often ill as a child</li></ul></section>
<section data-mw-section-id="3"><div class="mw-heading mw-heading3"><h3 id="Adult_years">Adult years</h3></div>
<p>In 1835 she married William King, who became Earl of Lovelace in 1838.</p></section>
</section>
<section data-mw-section-id="4"><div class="mw-heading mw-heading2"><h2 id="Work">Work</h2></div>
<p>Between 1842 and 1843 Ada translated an article by Luigi Menabrea about the Analytical Engine and added her own notes. Note G describes an algorithm for computing Bernoulli numbers.</p>
<table class="wikitable"><tbody><tr><th>Year</th><th>Event</th></tr><tr><td>1842</td><td>Translation of Menabrea</td></tr><tr><td>1843</td><td>Notes published</td></tr></tbody></table>
<blockquote><p>The Analytical Engine weaves algebraic patterns just as the Jacquard loom weaves flowers and leaves.</p></blockquote>
</section>
<section data-mw-section-id="5"><div class="mw-heading mw-heading2"><h2 id="See_also">See also</h2></div><ul><li><a href="Ada_(programming_language)">Ada (programming language)</a></li></ul></section>
<section data-mw-section-id="6"><div class="mw-heading mw-heading2"><h2 id="References">References</h2></div>
<div class="reflist"><ol class="references"><li id="cite_note-1">Toole, Betty Alexandra (1998). Ada, the Enchantress of Numbers.</li></ol></div></section>
<div class="navbox">Navbox: People in computing</div>
""")

LONG_SECTIONS = "".join(
    f'<section><div class="mw-heading mw-heading2"><h2 id="S{i}">Topic {i}</h2></div>'
    + "".join(f"<p>Paragraph {j} of topic {i}. " + ("Filler sentence about the analytical engine. " * 12) + "</p>" for j in range(3))
    + ("<p>Steam locomotives pulled the first trains; a locomotive weighed many tonnes.</p>" if i == 9 else "")
    + "</section>"
    for i in range(1, 13))
LONG = page("Long Article", "<section><p>Lead paragraph of a very long article about engines.</p></section>" + LONG_SECTIONS)

ACDC = page("AC/DC", '<section><p>AC/DC are an Australian rock band. Not related to <a href="../Ada_Lovelace">Ada Lovelace</a>.</p></section>', prefix="../")

BABBAGE = page("Charles Babbage", '<section><p><b>Charles Babbage</b> (26 December 1791 &ndash; 18 October 1871) was an English polymath who originated the concept of a digital programmable computer and designed the <a href="Analytical_Engine">Analytical Engine</a>.</p></section>')
ENGINE = page("Analytical Engine", '<section><p>The <b>Analytical Engine</b> was a proposed digital mechanical general-purpose computer designed by <a href="Charles_Babbage">Charles Babbage</a>. It was first described in 1837.</p></section>')


MAIN = page("Main Page", """
<div id="mp-upper">
<div id="mp-left" class="MainPageBG mp-box">
<h2 id="From_today's_featured_article" class="mp-h2">From today's featured article</h2>
<div id="mp-tfa" class="mp-contains-float"><div id="mp-tfa-img"><a href="./Ada_Lovelace"><img src="./ada.png" width="100" height="120" alt="Ada"></a></div>
<p><i><b><a href="./Analytical_Engine">The Analytical Engine</a></b></i> was a proposed mechanical general-purpose computer designed by <a href="./Charles_Babbage">Charles Babbage</a>, first described in 1837. (<b><a href="./Analytical_Engine">Full article...</a></b>)</p>
<div class="tfa-recent">Recently featured: <a href="./Ada_Lovelace">Ada Lovelace</a></div>
<div class="hlist tfa-footer noprint"><ul><li><a href="./Wikipedia:Today%27s_featured_article/Archive">Archive</a></li><li><a href="https://lists.wikimedia.org/">By email</a></li></ul></div></div>
<h2 id="Did_you_know_..." class="mp-h2">Did you know ...</h2>
<div id="mp-dyk"><ul><li>... that <b><a href="./Ada_Lovelace">Ada Lovelace</a></b> wrote an algorithm for Bernoulli numbers?</li><li>... that the <a href="./AC/DC">AC/DC</a> article has a slash in its title?</li></ul>
<div class="dyk-footer hlist noprint"><a href="./Wikipedia:Did_you_know">Start a new article</a></div></div>
</div>
<div id="mp-right" class="MainPageBG mp-box">
<h2 id="In_the_news" class="mp-h2">In the news</h2>
<div id="mp-itn"><ul><li>Test news item about the <a href="./Analytical_Engine">Analytical Engine</a>.</li></ul><div class="itn-footer hlist noprint">Ongoing: nothing</div></div>
<h2 id="On_this_day" class="mp-h2">On this day</h2>
<div id="mp-otd"><p><b><a href="./October_1">October 1</a></b></p><ul><li>STALE snapshot day entry</li></ul></div>
</div></div>
<div id="mp-lower" class="MainPageBG mp-box"><h2 id="Today's_featured_picture" class="mp-h2">Today's featured picture</h2>
<div id="mp-tfp"><a href="./Ada_Lovelace"><img src="./ada.png" width="300" alt=""></a><p>A portrait test picture. <a href="https://commons.wikimedia.org/">Commons</a></p></div></div>
""")

def date_article(title, tag):
    return page(title, f"""<section><p><b>{title}</b> is the 314th day of the year.</p></section>
<section><div class="mw-heading mw-heading2"><h2 id="Events">Events</h2></div>
<div class="mw-heading mw-heading3"><h3 id="Pre-1600">Pre-1600</h3></div>
<ul><li><a href="./1444">1444</a> &ndash; <a href="./Battle_of_Varna">Battle of Varna</a>: {tag} event one.</li>
<li><a href="./1483">1483</a> &ndash; Second {tag} event about <a href="./Charles_Babbage">Babbage</a>.</li>
<li><a href="./1500">1500</a><ul><li>Nested item that should be skipped</li></ul></li></ul>
<div class="mw-heading mw-heading3"><h3 id="1601–1900">1601–1900</h3></div>
<ul><li><a href="./1837">1837</a> &ndash; The <a href="./Analytical_Engine">Analytical Engine</a> is described ({tag}).</li>
<li><a href="./1843">1843</a> &ndash; <a href="./Ada_Lovelace">Ada Lovelace</a> publishes her notes ({tag}).</li></ul>
<div class="mw-heading mw-heading3"><h3 id="1901–present">1901–present</h3></div>
<ul><li><a href="./1973">1973</a> &ndash; <a href="./AC/DC">AC/DC</a> forms ({tag}).</li>
<li><a href="./1999">1999</a> &ndash; Sixth {tag} event.<sup class="reference"><a href="#cite_note-1">[1]</a></sup></li></ul></section>
<section><div class="mw-heading mw-heading2"><h2 id="Births">Births</h2></div>
<ul><li><a href="./1815">1815</a> &ndash; <a href="./Ada_Lovelace">Ada Lovelace</a>, English mathematician (d. 1852)</li>
<li><a href="./1791">1791</a> &ndash; <a href="./Charles_Babbage">Charles Babbage</a>, English polymath (d. 1871)</li></ul></section>
<section><div class="mw-heading mw-heading2"><h2 id="Deaths">Deaths</h2></div>
<ul><li><a href="./1852">1852</a> &ndash; <a href="./Ada_Lovelace">Ada Lovelace</a>, English mathematician (b. 1815)</li></ul></section>
<section><div class="mw-heading mw-heading2"><h2 id="References">References</h2></div><ul><li>1999 - not an event</li></ul></section>""")

INDEX = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>Test Wikipedia</title><link href="style.css" rel="stylesheet"></head>
<body><h1>Test Wikipedia</h1><ul><li><a href="Ada_Lovelace">Ada Lovelace</a></li><li><a href="Charles_Babbage">Charles Babbage</a></li>
<li><a href="AC/DC">AC/DC</a></li><li><a href="Long_Article">Long Article</a></li><li><a href="https://example.org/">External link</a></li></ul></body></html>"""


INTERNET = page("Internet", "<section><p>The <b>Internet</b> is the global system of interconnected computer networks. Its history is told in <a href=\"History_of_the_Internet\">History of the Internet</a>.</p></section>")
HISTORY_INTERNET = page("History of the Internet", "<section><p>The <b>history of the Internet</b> began with research into packet switching and the ARPANET in the 1960s.</p></section>"
                        "<section><div class=\"mw-heading mw-heading2\"><h2 id=\"ARPANET\">ARPANET</h2></div><p>ARPANET went online in 1969.</p></section>")
MERCURY = page("Mercury", "<section><p><b>Mercury</b> may refer to:</p><ul><li><a href=\"Mercury_(planet)\">Mercury (planet)</a>, the closest planet to the Sun</li><li>Mercury (element), a chemical element</li></ul></section>")
MERCURY_PLANET = page("Mercury (planet)", "<section><p><b>Mercury</b> is the first planet from the Sun and the smallest in the Solar System.</p></section>")


EMU = page("Emu", "<section><p>The <b>emu</b> is a large flightless bird found across Australia. Its history with farmers includes the <a href=\"Emu_War\">Emu War</a> of 1932.</p></section>")
EMU_WAR = page("Emu War", "<section><p>The <b>Emu War</b> was a military operation in Australia in 1932 against emus. Emu numbers were high; the emu history of the district, and the history of Australia's wheat farms, explain why emu culls were tried.</p></section>")
EMU_PLAINS = page("Emu Plains", "<section><p><b>Emu Plains</b> is a suburb of Sydney, Australia. The history of Emu Plains begins with an emu sighting; emu history is part of Australia's local history.</p></section>")
SYDNEY = page("Sydney", "<section><p><b>Sydney</b> is the largest city in Australia.</p></section>")


def build(out):
    """Write the test ZIM to `out` (a path)."""
    with Creator(str(out)).config_indexing(True, "eng") as c:
        c.set_mainpath("index")
        for k, v in {"Name": "wikipedia_en_all", "Title": "Wikipedia", "Language": "eng", "Creator": "Wikipedia",
                     "Publisher": "Test", "Date": "2026-10-01", "Description": "Test ZIM in modern mwoffliner layout",
                     "Flavour": "maxi"}.items():
            c.add_metadata(k, v)
        c.add_item(It("index", "Test Wikipedia", "text/html", INDEX))
        c.add_item(It("Ada_Lovelace", "Ada Lovelace", "text/html", ADA))
        c.add_item(It("Charles_Babbage", "Charles Babbage", "text/html", BABBAGE))
        c.add_item(It("Analytical_Engine", "Analytical Engine", "text/html", ENGINE))
        c.add_item(It("AC/DC", "AC/DC", "text/html", ACDC))
        c.add_item(It("Long_Article", "Long Article", "text/html", LONG))
        c.add_item(It("Main_Page", "Main Page", "text/html", MAIN))
        c.add_item(It("November_10", "November 10", "text/html", date_article("November 10", "Nov10")))
        c.add_item(It("November_11", "November 11", "text/html", date_article("November 11", "Nov11")))
        for t in ("Science", "History", "Mathematics"):
            c.add_item(It(t, t, "text/html", page(t, f"<section><p><b>{t}</b> is a broad subject area covered by many articles.</p></section>")))
        c.add_item(It("style.css", "", "text/css", "body{font-family:Georgia,serif;margin:1.5em;max-width:46em} h2{border-bottom:1px solid #ccc}", front=False))
        c.add_item(It("ada.png", "", "image/png", PNG, front=False))
        c.add_redirection("Lovelace", "Lovelace", "Ada_Lovelace", {Hint.FRONT_ARTICLE: True})
        c.add_item(It("Emu", "Emu", "text/html", EMU))
        c.add_item(It("Emu_War", "Emu War", "text/html", EMU_WAR))
        c.add_item(It("Emu_Plains", "Emu Plains", "text/html", EMU_PLAINS))
        c.add_item(It("Sydney", "Sydney", "text/html", SYDNEY))
        c.add_item(It("Internet", "Internet", "text/html", INTERNET))
        c.add_item(It("History_of_the_Internet", "History of the Internet", "text/html", HISTORY_INTERNET))
        c.add_item(It("Mercury", "Mercury", "text/html", MERCURY))
        c.add_item(It("Mercury_(planet)", "Mercury (planet)", "text/html", MERCURY_PLANET))
    return out


if __name__ == "__main__":
    import sys
    print("wrote", build(sys.argv[1]))
