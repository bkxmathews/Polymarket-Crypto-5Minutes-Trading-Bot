"""Simulate the Termux API surface even for children started with -I -S."""


def omit_link(copy):
    # Only instrument a disposable copy of the practice package.
    init = copy / "practice" / "__init__.py"
    with init.open("a") as target:
        target.write("\nimport os\nif hasattr(os, 'link'):\n    del os.link\n")
