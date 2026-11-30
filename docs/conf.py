"""Configuração da documentação Sphinx do projeto."""

from datetime import datetime

project = "My Agent"
copyright = f"{datetime.now().year}, Levi-Magny"
author = "Levi-Magny"
release = "0.1.0"

extensions = [
    "myst_parser",
    "sphinx_copybutton",
]

source_suffix = {
    ".rst": "restructuredtext",
    ".md": "markdown",
}

templates_path = ["_templates"]
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store"]
language = "pt_BR"

html_theme = "furo"
html_title = "My Agent"
html_static_path = ["_static"]

myst_heading_anchors = 3
myst_enable_extensions = [
    "attrs_block",
    "colon_fence",
    "deflist",
    "fieldlist",
]

copybutton_prompt_text = r">>> |\.\.\. |\$ "
copybutton_prompt_is_regexp = True
