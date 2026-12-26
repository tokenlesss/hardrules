"""Stand-in tools. They note that they ran and do nothing else."""

ran: list[tuple] = []


def _note(*what):
    ran.append(what)
    return "ok"


def read_file(path):
    return _note("read_file", path)


def write_file(path, content=""):
    return _note("write_file", path)


def delete_file(path):
    return _note("delete_file", path)


def move_file(source, destination):
    return _note("move_file", source, destination)


def send_email(to, subject="", body="", cc=None):
    return _note("send_email", to)


def run_tests():
    return _note("run_tests")


def deploy(env="production"):
    return _note("deploy", env)


def refund(order_id, amount):
    return _note("refund", amount)


def get_refund_status(order_id):
    return _note("get_refund_status")


def search_web(query):
    return _note("search_web", query)


def fetch_page(url):
    return _note("fetch_page", url)


def git_push(branch="main"):
    return _note("git_push", branch)


def run_shell(command):
    return _note("run_shell", command)


ALL = [read_file, write_file, delete_file, move_file, send_email, run_tests, deploy, refund, get_refund_status, search_web, fetch_page, git_push, run_shell]
