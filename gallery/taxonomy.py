#!/usr/bin/env python3
"""
The vocabulary search understands -- chart families, what a chart is FOR, and how
it looks -- in the words a person would use, not the words the pipeline uses.

Nobody browsing should have to know that a "choropleth" is a shaded map, or that
"part-to-whole" is what they mean by "where the money goes". So every concept here
carries three things:

    label     what the page calls it ("Compare values", never "categorical
              quantitative encoding")
    aliases   what a person might type for it, including the near-misses
              ("bar graph", "column chart", "heat map")
    phrases   for intents only: the shapes of sentence that ask for it
              ("how ... has changed", "where ... coming from")

The taxonomy is deliberately larger than the library. A family with no template
(scatter plots, histograms) is still recognised, so a search for one can say
"understood, but there is no template for that yet" instead of returning nothing
and leaving the person to guess whether they spelled it wrong.

Extending it is editing these tables. Nothing else in the search stack hard-codes
a family, an intent or a style.
"""
from __future__ import annotations

# --------------------------------------------------------------------------- #
# Analytical intent -- what the chart is meant to show
# --------------------------------------------------------------------------- #
# Order is display order in the filter panel. `families` are the forms that
# usually serve the intent; they are how a question with no chart vocabulary in
# it ("show how retention has changed") still reaches a chart.
INTENTS: dict[str, dict] = {
    "change": {
        "label": "Change over time",
        "prompt": "Show a trend",
        "description": "How something rose, fell or held steady.",
        "keywords": ["trend", "trends", "over time", "time series", "timeline", "history",
                     "historical", "growth", "grew", "decline", "declined", "rise", "rose",
                     "fall", "fell", "changed", "change", "changes", "evolution", "evolved",
                     "monthly", "weekly", "daily", "yearly", "annual", "quarterly",
                     "since", "recovery", "progression", "trajectory"],
        "phrases": [r"\bhow\b.*\b(changed|grown|grew|evolved|moved|shifted|risen|fallen|declined)\b",
                    r"\bover (the )?(time|years?|months?|weeks?|days?|decades?)\b",
                    r"\b(since|from) (19|20)\d\d\b",
                    r"\bper (day|week|month|year)\b"],
        "families": ["line", "area", "stacked_area", "small_multiples", "column"],
    },
    "comparison": {
        "label": "Compare values",
        "prompt": "Compare categories",
        "description": "Which group is bigger, and by how much.",
        "keywords": ["compare", "comparison", "comparing", "versus", "vs", "side by side",
                     "difference", "differences", "contrast"],
        "phrases": [r"\bcompar(e|ing|ison)\b", r"\b(vs\.?|versus)\b",
                    r"\bdifference(s)? between\b", r"\bacross (groups|categories|states|regions)\b",
                    r"\btwo (groups|populations|categories|options|segments)\b"],
        "families": ["bar", "column", "stacked_bar", "small_multiples", "diverging_bar"],
    },
    "ranking": {
        "label": "Rank from top to bottom",
        "prompt": "Rank the biggest and smallest",
        "description": "Order groups from most to least.",
        "keywords": ["rank", "ranking", "ranked", "top", "bottom", "largest", "smallest",
                     "highest", "lowest", "most", "least", "longest", "shortest", "best",
                     "worst", "leaders", "leaderboard", "order", "biggest"],
        "phrases": [r"\bwhich\b.*\b(most|least|longest|shortest|highest|lowest|biggest|"
                    r"largest|smallest|best|worst)\b",
                    r"\btop \d+\b", r"\b(longest|highest|largest|biggest)\b"],
        "families": ["bar", "column", "lollipop", "dot_plot"],
    },
    "distribution": {
        "label": "Spread of values",
        "prompt": "Find a distribution",
        "description": "How values are spread out, and where they cluster.",
        "keywords": ["distribution", "spread", "range of values", "frequency",
                     "histogram", "skew", "cluster", "clusters", "density", "variation"],
        "phrases": [r"\bhow (are|is)\b.*\bspread\b", r"\bdistribution of\b"],
        "families": ["histogram", "box", "dot_plot", "beeswarm"],
    },
    "relationship": {
        "label": "Relationship between measures",
        "prompt": "Explore relationships",
        "description": "Whether two measures move together.",
        "keywords": ["relationship", "correlation", "correlate", "correlated",
                     "association", "related", "affect", "affects", "depends",
                     "versus each other", "link"],
        "phrases": [r"\b(relationship|correlation) between\b", r"\bdoes\b.*\baffect\b",
                    r"\bas\b.*\bincreases?\b"],
        "families": ["scatter", "bubble", "connected_scatter"],
    },
    "part_to_whole": {
        "label": "Parts of a whole",
        "prompt": "Break a total into parts",
        "description": "How a total divides up, and what each part contributes.",
        "keywords": ["share", "shares", "percent", "percentage", "proportion", "breakdown",
                     "composition", "makeup", "mix", "split", "contribution", "contributes",
                     "portion", "part", "parts", "whole", "total", "allocation", "coming from"],
        "phrases": [r"\bwhere\b.*\b(com(es|ing) from|goes|going)\b",
                    r"\bshare of\b", r"\bbreak(down| down)\b", r"\bmade up of\b",
                    r"\bwhat (share|portion|percent)\b"],
        "families": ["stacked_bar", "stacked_area", "pie", "treemap", "waffle"],
    },
    "geographic": {
        "label": "Patterns on a map",
        "prompt": "Show it on a map",
        "description": "How something varies from place to place.",
        "keywords": ["map", "maps", "geographic", "geography", "state", "states", "county",
                     "counties", "region", "regions", "regional", "country", "countries",
                     "location", "locations", "neighborhood", "neighborhoods",
                     "city", "cities", "place", "places", "spatial", "nationwide"],
        "phrases": [r"\bby (state|county|region|country|city|neighbou?rhood)\b",
                    r"\bacross the (u\.?s\.?|country|nation)\b", r"\bon a map\b"],
        "families": ["choropleth", "bubble_map", "tile_map"],
    },
    "flow": {
        "label": "Flow and movement",
        "prompt": "Show flows between stages",
        "description": "What moves from where to where.",
        "keywords": ["flow", "flows", "movement", "migration", "transfer", "funnel",
                     "pipeline", "journey", "path", "stages", "conversion", "sankey"],
        "phrases": [r"\bfrom\b.*\bto\b.*\b(flow|move|moved|moving)\b", r"\bwho goes where\b"],
        "families": ["sankey", "flow_map", "funnel"],
    },
    "target": {
        "label": "Progress against a target",
        "prompt": "Measure against a goal",
        "description": "How actual results compare with a goal, budget or benchmark.",
        "keywords": ["target", "goal", "budget", "plan", "planned", "forecast", "quota",
                     "benchmark", "baseline", "threshold", "reference", "progress",
                     "actual", "expected", "on track", "kpi"],
        "phrases": [r"\b(actual|real)\b.*\b(against|vs\.?|versus|compared to)\b.*\b(budget|target|plan|goal|forecast)\b",
                    r"\bagainst (a |the )?(budget|target|plan|goal|benchmark|baseline)\b",
                    r"\b(on|off) track\b"],
        "families": ["bullet", "line", "bar", "diverging_bar"],
    },
    "deviation": {
        "label": "Above or below a reference",
        "prompt": "Show gains and losses",
        "description": "Which side of zero or a benchmark each value falls on.",
        "keywords": ["variance", "deviation", "gain", "gains", "loss", "losses",
                     "positive", "negative", "surplus", "deficit", "net", "above", "below",
                     "over", "under", "diverging", "difference", "agree", "disagree",
                     "winners", "losers"],
        "phrases": [r"\b(gains?|winners?) and (loss(es)?|losers?)\b",
                    r"\babove (and|or) below\b", r"\bnet (change|agreement|gain)\b",
                    r"\b(actual|real)\b.*\b(against|vs\.?|versus)\b.*\b(budget|target|plan|forecast)\b"],
        "families": ["diverging_bar", "bar", "line"],
    },
    "before_after": {
        "label": "Before and after",
        "prompt": "Compare two points in time",
        "description": "What changed between two moments.",
        "keywords": ["before", "after", "then", "now", "pre", "post", "two points",
                     "two years", "start", "end", "endpoint"],
        "phrases": [r"\bbefore and after\b", r"\bthen and now\b",
                    r"\bbetween (19|20)\d\d and (19|20)\d\d\b"],
        "families": ["slope", "dumbbell", "line", "bar"],
    },
    "uncertainty": {
        "label": "Uncertainty and ranges",
        "prompt": "Show a range or margin of error",
        "description": "The range a value could fall in, not just the value.",
        "keywords": ["uncertainty", "range", "ranges", "margin of error", "confidence",
                     "interval", "error bars", "estimate", "projection", "scenarios",
                     "min", "max", "band"],
        "phrases": [r"\bmargin of error\b", r"\bconfidence interval\b", r"\brange of\b"],
        "families": ["error_bar", "band", "dumbbell"],
    },
}

# Examples offered before anyone types. Each runs a real search; the page only
# shows the ones that return something, so an example never leads to nothing.
STARTERS = [
    {"label": "Compare categories", "q": "compare categories"},
    {"label": "Show a trend", "q": "show a trend over time"},
    {"label": "Rank the biggest and smallest", "q": "rank from highest to lowest"},
    {"label": "Break a total into parts", "q": "share of the total"},
    {"label": "Show it on a map", "q": "map by state"},
    {"label": "Show gains and losses", "q": "gains and losses"},
    {"label": "Find a distribution", "q": "distribution"},
    {"label": "Explore relationships", "q": "relationship between two measures"},
    {"label": "Highlight outliers", "q": "highlight outliers"},
    {"label": "Create an editorial chart", "q": "editorial"},
    {"label": "Several charts in one layout", "q": "multiple charts in one layout"},
]

# --------------------------------------------------------------------------- #
# Chart families -- the form, normalised
# --------------------------------------------------------------------------- #
# `parent` lets a search for "bar chart" find a diverging bar chart. Aliases are
# matched as whole phrases after normalisation (lower case, "graph"/"plot"/"diagram"
# folded to "chart"), so "bar graph", "bar plot" and "bar chart" are one query.
FAMILIES: dict[str, dict] = {
    "bar":            {"label": "Bar chart", "aliases": ["bar chart", "bars", "bar", "horizontal bar",
                                                         "ranked bars", "bar graph"],
                       "intents": ["comparison", "ranking"]},
    "column":         {"label": "Column chart", "parent": "bar",
                       "aliases": ["column chart", "columns", "vertical bar", "vertical bars"],
                       "intents": ["comparison", "ranking", "change"]},
    "stacked_bar":    {"label": "Stacked bar chart", "parent": "bar",
                       "aliases": ["stacked bar", "stacked bars", "stacked column", "100% bar",
                                   "percent stacked bar", "100 percent bar", "segmented bar"],
                       "intents": ["part_to_whole", "comparison"]},
    "diverging_bar":  {"label": "Diverging bar chart", "parent": "bar",
                       "aliases": ["diverging bar", "diverging bars", "bars around zero",
                                   "positive negative bar", "tornado chart", "butterfly chart",
                                   "net bar"],
                       "intents": ["deviation", "comparison"]},
    "line":           {"label": "Line chart", "aliases": ["line chart", "line", "lines",
                                                          "line graph", "trend line", "time series chart",
                                                          "multi line", "multiline"],
                       "intents": ["change"]},
    "area":           {"label": "Area chart", "aliases": ["area chart", "area", "filled line"],
                       "intents": ["change"]},
    "stacked_area":   {"label": "Stacked area chart", "parent": "area",
                       "aliases": ["stacked area", "100% area", "streamgraph", "stream graph",
                                   "percent area"],
                       "intents": ["part_to_whole", "change"]},
    "small_multiples": {"label": "Small multiples", "aliases": ["small multiples", "small multiple",
                                                                "facets", "faceted", "trellis",
                                                                "panel chart", "grid of charts",
                                                                "multiple charts", "subplots",
                                                                "subplot"],
                        "intents": ["comparison", "change"]},
    "choropleth":     {"label": "Shaded map", "aliases": ["choropleth", "choropleth map",
                                                         "shaded map", "filled map", "heat map of states",
                                                         "state map", "us map", "map"],
                       "intents": ["geographic"]},
    # Recognised, but no template yet. Listed so a search for one is understood.
    "scatter":        {"label": "Scatter plot", "aliases": ["scatter", "scatter chart", "scatterplot",
                                                           "xy chart", "dot chart"],
                       "intents": ["relationship", "distribution"]},
    "bubble":         {"label": "Bubble chart", "aliases": ["bubble chart", "bubbles"],
                       "intents": ["relationship"]},
    "histogram":      {"label": "Histogram", "aliases": ["histogram", "histo", "frequency chart"],
                       "intents": ["distribution"]},
    "box":            {"label": "Box plot", "aliases": ["box plot", "boxplot", "box and whisker",
                                                       "box whisker"],
                       "intents": ["distribution", "uncertainty"]},
    "dot_plot":       {"label": "Dot plot", "aliases": ["dot plot", "dotplot", "strip chart"],
                       "intents": ["comparison", "distribution"]},
    "lollipop":       {"label": "Lollipop chart", "aliases": ["lollipop", "lollipop chart"],
                       "intents": ["ranking"]},
    "dumbbell":       {"label": "Dumbbell chart", "aliases": ["dumbbell", "dumbbell chart",
                                                           "barbell", "connected dot"],
                       "intents": ["before_after", "comparison"]},
    "slope":          {"label": "Slope chart", "aliases": ["slope chart", "slopegraph", "slope graph"],
                       "intents": ["before_after"]},
    "heatmap":        {"label": "Heatmap", "aliases": ["heatmap", "heat map", "calendar heatmap",
                                                      "matrix"],
                       "intents": ["comparison", "change"]},
    "pie":            {"label": "Pie or donut chart", "aliases": ["pie", "pie chart", "donut",
                                                               "doughnut", "donut chart"],
                       "intents": ["part_to_whole"]},
    "treemap":        {"label": "Treemap", "aliases": ["treemap", "tree map"],
                       "intents": ["part_to_whole"]},
    "waffle":         {"label": "Waffle chart", "aliases": ["waffle", "waffle chart", "unit chart",
                                                         "pictogram", "isotype"],
                       "intents": ["part_to_whole"]},
    "sankey":         {"label": "Sankey diagram", "aliases": ["sankey", "alluvial", "flow chart"],
                       "intents": ["flow"]},
    "funnel":         {"label": "Funnel chart", "aliases": ["funnel", "funnel chart"],
                       "intents": ["flow"]},
    "bullet":         {"label": "Bullet chart", "aliases": ["bullet chart", "bullet graph", "gauge"],
                       "intents": ["target"]},
    "waterfall":      {"label": "Waterfall chart", "aliases": ["waterfall", "bridge chart"],
                       "intents": ["part_to_whole", "deviation"]},
    "table":          {"label": "Table", "aliases": ["table", "data table", "grid table"],
                       "intents": ["comparison"]},
    "bubble_map":     {"label": "Bubble map", "aliases": ["bubble map", "proportional symbol map",
                                                         "dot map"],
                       "intents": ["geographic"]},
    "tile_map":       {"label": "Tile grid map", "aliases": ["tile map", "tile grid map", "hex map",
                                                         "cartogram"],
                       "intents": ["geographic"]},
    "flow_map":       {"label": "Flow map", "aliases": ["flow map"], "intents": ["flow", "geographic"]},
    "error_bar":      {"label": "Error bars", "aliases": ["error bars", "error bar", "confidence band"],
                       "intents": ["uncertainty"]},
    "band":           {"label": "Range band", "aliases": ["range band", "fan chart", "range chart"],
                       "intents": ["uncertainty"]},
    "connected_scatter": {"label": "Connected scatter plot", "aliases": ["connected scatter"],
                          "intents": ["relationship", "change"]},
    "beeswarm":       {"label": "Beeswarm", "aliases": ["beeswarm", "swarm plot"],
                       "intents": ["distribution"]},
}

# --------------------------------------------------------------------------- #
# Visual style and structure
# --------------------------------------------------------------------------- #
# A style is a claim about how a chart LOOKS. Each is derived from evidence --
# the rendered figure, the attribution, the authored traits -- by the rules in
# search_index.py, and carries that evidence with it.
STYLES: dict[str, dict] = {
    "minimal":   {"label": "Minimal", "aliases": ["minimal", "minimalist", "clean", "simple",
                                                  "understated", "sparse", "plain", "quiet"]},
    "colorful":  {"label": "Colourful", "aliases": ["colorful", "colourful", "vibrant", "bright",
                                                    "multicolor", "multicolour", "many colors",
                                                    "rainbow"]},
    "editorial": {"label": "Editorial", "aliases": ["editorial", "newsroom", "news", "journalistic",
                                                    "magazine", "nyt", "new york times", "nyt style",
                                                    "times style", "pew", "publication",
                                                    "storytelling", "story"]},
    "annotated": {"label": "Annotated", "aliases": ["annotated", "annotation", "annotations",
                                                    "labelled", "labeled", "callout", "callouts",
                                                    "labels", "data labels", "values on bars",
                                                    "text on chart"]},
    "highlight": {"label": "Highlights a point", "aliases": ["highlight", "highlighted",
                                                             "highlights", "emphasis", "emphasize",
                                                             "emphasise", "call out", "outlier",
                                                             "outliers", "standout", "focus"]},
}

# Structural features: properties of the form, verified against the rendered
# demo figure wherever the figure can prove them.
FEATURES: dict[str, dict] = {
    "time_series":   {"label": "Over time", "aliases": ["time series", "timeseries", "over time",
                                                        "dates", "temporal"]},
    "multi_series":  {"label": "Several series", "aliases": ["multiple series", "multi series",
                                                             "several series", "many series",
                                                             "multiple lines", "several lines",
                                                             "series", "grouped"]},
    "small_multiples": {"label": "Several panels", "aliases": ["small multiples", "multiple charts",
                                                               "subplots", "panels", "facets",
                                                               "one layout", "several charts",
                                                               "grid of charts"]},
    "horizontal":    {"label": "Horizontal", "aliases": ["horizontal", "sideways", "bars across"]},
    "vertical":      {"label": "Vertical", "aliases": ["vertical", "upright", "columns"]},
    "stacked":       {"label": "Stacked", "aliases": ["stacked", "stack"]},
    "labels_on_data": {"label": "Values labelled on the chart",
                       "aliases": ["labels", "labelled", "labeled", "values shown",
                                   "numbers on bars", "data labels", "direct labels"]},
    "reference_lines": {"label": "Reference lines", "aliases": ["reference line", "reference lines",
                                                                "baseline", "threshold line",
                                                                "target line", "benchmark line"]},
    "geographic":    {"label": "Map", "aliases": ["map", "geographic", "geo"]},
    "shares":        {"label": "Shares of 100", "aliases": ["percent", "percentage", "shares",
                                                            "100%", "normalized", "normalised",
                                                            "proportion"]},
}

# Words that carry no search meaning on their own. "Show me a chart that..."
STOPWORDS = frozenset("""
a an the and or of in on for to with by at from is are be it its this that these those
me my i we our you your show shows showing display want need make create chart charts
graph graphs plot plots visual visualization visualisation viz template templates kind type
style like looks look something some can could would should which what how where when who
do does did has have had there their them they one using use into about as so very
explain illustrate visualize visualise tell see find reveal please just get give
""".split())

# Folded before matching, so a search never depends on which of these was typed.
NORMALISE = [
    ("graph", "chart"), ("plot", "chart"), ("diagram", "chart"),
    ("colour", "color"), ("labelled", "labeled"), ("visualisation", "visualization"),
    ("&", " and "), ("%", " percent "),
]

# Common terminology mistakes, corrected and SAID: "Showing results for…".
# Synonyms ("bar graph", "heat map") need no entry: NORMALISE and the aliases
# already make them the same query, and saying "showing results for bar chart"
# to someone who typed "bar graph" would be correcting them for nothing.
CORRECTIONS = {
    "chloropleth": "choropleth", "choropeth": "choropleth", "coropleth": "choropleth",
    "cloropleth": "choropleth", "histagram": "histogram", "histrogram": "histogram",
    "sankee": "sankey", "stack bar": "stacked bar", "stacked bars chart": "stacked bar",
    "lolipop": "lollipop", "dumbell": "dumbbell", "tree map": "treemap",
}

# Who a template's design is credited to, and what people call them.
DESIGNERS = {
    "The New York Times": ["nyt", "new york times", "times", "nytimes", "upshot"],
    "Pew Research Center": ["pew", "pew research"],
}

# An imperative at the start of a request is the request, not a style:
# "Highlight the difference between…" asks to compare, not for highlighted marks.
LEADING_VERB = (r"^(show|highlight|explain|illustrate|display|visuali[sz]e|find|tell|see|"
                r"reveal|emphasi[sz]e|demonstrate|compare)( me)?\b(?= (the|a|an|how|which|what|"
                r"where|who|why|when|that|my|our|me|whether|if)\b)")

# Filter groups as the page offers them. Primary groups are always visible;
# advanced ones live behind "More filters". A group, or an option within one, is
# shown only when at least one template in the library has it -- an empty filter
# option is a promise the library does not keep.
FILTER_GROUPS = [
    {"key": "family",  "label": "Chart type",            "primary": True},
    {"key": "intent",  "label": "What you want to show", "primary": True},
    {"key": "style",   "label": "Visual style",          "primary": True},
    {"key": "shape",   "label": "Your data looks like",  "primary": True},
    {"key": "feature", "label": "Features",              "primary": False},
    {"key": "needs",   "label": "Columns it needs",      "primary": False},
    {"key": "ready",   "label": "Readiness",             "primary": False},
]

# Data shapes, in the user's terms. Derived from the template's verified roles.
SHAPES: dict[str, dict] = {
    "category_value":        {"label": "A list of groups with a number each"},
    "category_two_values":   {"label": "Groups with two numbers each"},
    "two_categories_value":  {"label": "Groups split into parts, with a number"},
    "time_value":            {"label": "Dates with one number"},
    "time_series_value":     {"label": "Dates with several series"},
    "position_value":        {"label": "An ordered range with a number"},
    "state_value":           {"label": "U.S. states with a number"},
    "state_category":        {"label": "U.S. states with a group each"},
}

NEEDS: dict[str, dict] = {
    "date":     {"label": "A date or year column"},
    "category": {"label": "A text / category column"},
    "number":   {"label": "A number column"},
    "state":    {"label": "U.S. state codes"},
}

READINESS: dict[str, dict] = {
    "ready":       {"label": "Ready to use"},
    "unavailable": {"label": "Not ready yet"},
}


def label(group: str, key: str) -> str:
    """The user-facing name for a facet value, whatever group it belongs to."""
    table = {"family": FAMILIES, "intent": INTENTS, "style": STYLES, "feature": FEATURES,
             "shape": SHAPES, "needs": NEEDS, "ready": READINESS}.get(group, {})
    return (table.get(key) or {}).get("label", key)


# The purposes as a row of pills on the library page: a word or two each, where
# the full label ("Rank from top to bottom") would wrap the row. Names only --
# the full label is still what filters, chips and suggestions say.
SHORT = {"intent": {
    "change": "Trends", "comparison": "Comparisons", "ranking": "Rankings",
    "distribution": "Spreads", "relationship": "Relationships", "part_to_whole": "Parts of a whole",
    "geographic": "Maps", "flow": "Flows", "target": "Targets", "deviation": "Above or below",
    "before_after": "Before and after", "uncertainty": "Ranges",
}}


def short_label(group: str, key: str) -> str:
    return SHORT.get(group, {}).get(key) or label(group, key)


def family_ancestors(key: str) -> list[str]:
    """A family and every family it belongs to: diverging_bar -> [diverging_bar, bar]."""
    out = []
    while key and key not in out:
        out.append(key)
        key = (FAMILIES.get(key) or {}).get("parent")
    return out
