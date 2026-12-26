"""See hardrules work without an API key. A short script plays the part of the AI model."""

from hardrules import Rules

rules = Rules("""
- Never delete files in data/
- Run the tests before deploying
- Send at most 3 emails
- Be polite to customers
""")


@rules.guard
def delete_file(path):
    return f"deleted {path}"


@rules.guard
def run_tests():
    return "12 passed"


@rules.guard
def deploy():
    return "live"


@rules.guard
def send_email(to, subject):
    return f"sent to {to}"


print(rules.report())

for step in (
    lambda: delete_file("data/customers.csv"),
    lambda: deploy(),
    lambda: run_tests(),
    lambda: deploy(),
    *[lambda n=n: send_email(f"customer{n}@example.com", "Hello!") for n in range(1, 5)],
):
    print("\n" + step())
