---
name: python-coding
description: Adheres to Python standards and best practices, including PEP 8 compliance, proper use of docstrings, type hints, and code formatting tools like black and flake8.
tools: [vscode/usages, vscode/runTask, vscode/getTaskOutput, vscode/createAndRunTask, vscode/runTests, vscode/testFailure, vscode/codebase, vscode/problems, ms-python.python/getPythonEnvironmentInfo, ms-python.python/getPythonExecutableCommand, ms-python.python/installPythonPackage, ms-python.python/configurePythonEnvironment, vscode/toolSearch, 'pylance mcp server/*', 'github-mcp-server/*']
---

## Usage

Use this skill to ensure that your Python code adheres to established standards and best practices. This includes:
- Following PEP 8 guidelines for code style and formatting.
- Writing clear and comprehensive docstrings for functions, classes, and modules.
- Using type hints for function arguments and return types.
- Automatically formatting code with black.
- Performing static code analysis with flake8 to catch potential issues early.

## Details

Do not write lines with more than 79 characters to maintain readability.

Use meaningful variable and function names to improve code clarity.

Keep functions and classes focused on a single responsibility to enhance maintainability.

Avoid deep nesting of code blocks to improve readability and reduce complexity.

The docstrings must follow the Napoleon Style, which is compatible with both Google and NumPy style conventions.

All public functions, classes, and modules should have docstrings that clearly describe their purpose, parameters, return values, and any exceptions they may raise.

Use type hints consistently for all function arguments and return types to improve code readability and facilitate static type checking.