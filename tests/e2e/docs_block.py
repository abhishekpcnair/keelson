"""Print fenced block N (from 1) of language LANG under heading HEADING of docs/flux.md."""
import re, sys, textwrap
heading, lang, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
text = open("docs/flux.md").read()
part = re.split(r"(?m)^#{2,3} ", text)
body = next(p for p in part if p.split("\n", 1)[0] == heading)
blocks = re.findall(r"(?ms)^( *)```" + lang + r"\n(.*?)^\1```$", body)
out = textwrap.dedent(blocks[n - 1][1])
if lang == "sh":   # the only change: the chart of this commit in place of the unpublished release
    out = out.replace("oci://ghcr.io/abhishekpcnair/charts/keelson --version 0.6.0", "charts/keelson")
print(out, end="")
