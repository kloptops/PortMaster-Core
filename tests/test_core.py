import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "tools"))
from core import backup, build, check, ci, gh, legacy, listing, send, unit  # noqa: E402

REPO, NEW = "https://github.com/someone/my-ports", "https://github.com/PortsMaster/PortMaster-New"
INFO = {"version": 4, "name": "mygame.zip", "items": ["My Game.sh", "mygame"], "items_opt": [],
        "attr": {"title": "My Game", "porter": ["me"], "desc": "A game.", "inst": "Ready to run.", "genres": ["puzzle"], "image": None, "rtr": True, "runtime": [], "reqs": [], "arch": ["aarch64"], "min_glibc": ""}}


def write(folder, files):
    for n, text in files.items():
        p = folder / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text if isinstance(text, bytes) else text.encode())


def whole_port(root, **more):
    write(root / "ports/mygame", {"port.json": json.dumps(INFO), "README.md": "one\ntwo\nthree\nfour\nfive\nsix\n", "gameinfo.xml": "<gameList/>", "screenshot.jpg": b"picture", "My Game.sh": "#!/bin/bash\na\nb\nc\nd\ne\nf\ng\n",
                                  "mygame/data.bin": b"\0" * 1000, "mygame/mygame.gptk": "a = enter\n", **more})


class Case(unittest.TestCase):
    """Porters' repos are folders here: git is told to find github.com/someone there"""

    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.t)
        self.core, self.repo = self.t / "core", self.t / "someone/my-ports"
        self.core.mkdir()
        (self.repo / "ports").mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "uploadpack.allowAnySHA1InWant", "true")
        self.git("config", "uploadpack.allowFilter", "true")
        env = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": f"url.file://{self.t}/someone/.insteadOf", "GIT_CONFIG_VALUE_0": "https://github.com/someone/",
               "GIT_CONFIG_KEY_1": f"url.file://{self.t}/someone/my-ports.insteadOf", "GIT_CONFIG_VALUE_1": NEW, "CORE_GIT_PROTOCOLS": "file:https"}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(lambda: [os.environ.pop(k) if v is None else os.environ.__setitem__(k, v) for k, v in old.items()])

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True).stdout.strip()

    def push(self, **files):
        whole_port(self.repo) if not (self.repo / "ports/mygame").exists() else None
        write(self.repo / "ports/mygame", files)
        self.git("add", "-A"); self.git("commit", "-qm", "x", "--allow-empty")
        return self.git("rev-parse", "HEAD")

    def send(self, commit, root=None):
        return send.bring_in(root or self.core, {"repo": REPO, "commit": commit}, "ports", "mygame", owners=["someone"])


class Sending(Case):
    def test_an_entry_has_only_what_is_beside_the_folder(self):
        c = self.push(**{"build.sh": "true\n", "build.toml": "[source.x]\n", "patches/x/1.patch": "x"})
        u, clash = self.send(c)
        self.assertEqual({u.rel(p) for p in u.files()}, {"port.json", "README.md", "gameinfo.xml", "screenshot.jpg", "My Game.sh", "source.toml"})
        self.assertEqual(u.source(), {"owners": ["someone"], "repo": REPO, "commit": c})
        self.assertEqual(clash, [])

    def test_a_reviewers_fix_survives_the_next_version(self):
        u, _ = self.send(self.push())
        f = u.path / "My Game.sh"
        f.write_text(f.read_text().replace("a\nb\n", "a\nfixed by the crew\n"))
        c = self.push(**{"My Game.sh": "#!/bin/bash\na\nb\nc\nd\ne\nf\nnew from the porter\n", "mygame/data.bin": b"\1" * 1000})
        u, clash = self.send(c)
        self.assertEqual(f.read_text(), "#!/bin/bash\na\nfixed by the crew\nc\nd\ne\nf\nnew from the porter\n")
        self.assertEqual((clash, u.pin()["commit"]), ([], c))

    def test_the_porters_line_wins_when_both_changed_it_and_we_say_so(self):
        u, _ = self.send(self.push())
        (u.path / "README.md").write_text("crew\ntwo\nthree\nfour\nfive\nsix\n")
        _, clash = self.send(self.push(**{"README.md": "porter\ntwo\nthree\nfour\nfive\nsix\n"}))
        self.assertEqual(clash, ["README.md"])
        self.assertTrue((u.path / "README.md").read_text().startswith("porter"))

    def test_a_file_the_porter_deletes_goes(self):
        u, _ = self.send(self.push(**{"cover.jpg": b"c"}))
        (self.repo / "ports/mygame/cover.jpg").unlink()
        self.send(self.push())
        self.assertFalse((u.path / "cover.jpg").exists())

    def test_text_and_pictures_never_need_a_new_zip(self):
        u, _ = self.send(self.push())
        before = u.build_hash()
        info = json.loads(json.dumps(INFO))
        info["attr"].update(title="Better title", desc="Better.", genres=["rpg"], min_glibc="2.31")
        u, _ = self.send(self.push(**{"port.json": json.dumps(info), "README.md": "new", "screenshot.jpg": b"new", "cover.jpg": b"new"}))
        self.assertEqual(u.build_hash(), before)
        self.assertEqual(u.info()["attr"]["title"], "Better title")

    def test_the_script_and_the_game_do(self):
        u, _ = self.send(self.push())
        first = u.build_hash()
        u, _ = self.send(self.push(**{"My Game.sh": "#!/bin/bash\n"}))
        second = u.build_hash()
        u, _ = self.send(self.push(**{"mygame/data.bin": b"\2"}))
        third = u.build_hash()
        info = json.loads(json.dumps(INFO)); info["attr"]["runtime"] = ["frt_3.5.2.squashfs"]
        u, _ = self.send(self.push(**{"port.json": json.dumps(info)}))
        self.assertEqual(len({first, second, third, u.build_hash()}), 4)

    def test_a_legacy_port_can_be_taken_over(self):
        c = self.push()
        entry = legacy.port("mygame", self.repo, c, self.core)
        self.assertEqual(entry.pin(), {"repo": NEW, "commit": c})
        write(entry.path, {"README.md": "one\ntwo\nthree\nfour\nfive\nfixed here\n"})
        u, clash = self.send(self.push(**{"mygame/data.bin": b"\3", "README.md": "one, mine now\ntwo\nthree\nfour\nfive\nsix\n"}))
        self.assertEqual((u.pin()["repo"], u.source()["owners"], clash), (REPO, ["someone"], []))
        self.assertEqual((u.path / "README.md").read_text(), "one, mine now\ntwo\nthree\nfour\nfive\nfixed here\n")

    def test_a_finished_zip(self):
        whole_port(self.t / "w")
        w = unit.Port("mygame", self.t / "w")
        build.build(w, self.t / "out")
        z = self.t / "out/mygame.zip"
        digest = unit.file_hash(z)
        cache = self.t / "cache"; cache.mkdir(); shutil.copy(z, cache / digest)
        u = build.unpack_port("https://github.com/x", digest, self.t / "un", cache)
        self.assertEqual({u.rel(p) for p in u.files()}, {w.rel(p) for p in w.files()})
        build.build(u, self.t / "out2")
        self.assertEqual(unit.file_hash(self.t / "out2/mygame.zip"), digest)


class Building(Case):
    def test_the_entry_and_the_ports_repo_make_the_same_zip(self):
        u, _ = self.send(self.push())
        a = build.build(u, self.t / "a")
        b = build.build(unit.Port("mygame", self.repo), self.t / "b")
        self.assertEqual(a["files"], b["files"])
        self.assertEqual(a["files_hash"], b["files_hash"])
        self.assertEqual(set(zipfile.ZipFile(self.t / "a/mygame.zip").namelist()),
                         {"My Game.sh", "mygame/port.json", "mygame/README.md", "mygame/gameinfo.xml", "mygame/screenshot.jpg", "mygame/data.bin", "mygame/mygame.gptk"})

    def test_a_game_with_its_own_readme(self):
        self.push(**{"mygame/README.md": "the game's own"})
        a = build.build(unit.Port("mygame", self.repo), self.t / "a")
        z = zipfile.ZipFile(self.t / "a/mygame.zip")
        self.assertEqual((z.read("mygame/README.md")[:3], z.read("mygame/README.game.md")), (b"one", b"the game's own"))
        # and in a zip from PortMaster-New, where ours is mygame.md
        old = self.t / "old.zip"
        with zipfile.ZipFile(old, "w") as w:
            for n in z.namelist():
                w.writestr({"mygame/README.md": "mygame/mygame.md", "mygame/README.game.md": "mygame/README.md"}.get(n, n), z.read(n))
        cache = self.t / "cache"; cache.mkdir(); shutil.copy(old, cache / unit.file_hash(old))
        u = build.unpack_port("https://github.com/x", unit.file_hash(old), self.t / "un", cache)
        self.assertEqual(build.build(u, self.t / "b")["files"], a["files"])

    def include(self, files, name="loader-1.0"):
        z = self.t / f"{name}.include.zip"
        with zipfile.ZipFile(z, "w") as w:
            for n, text in files.items():
                w.writestr(n, text)
        (self.t / "records.json").write_text(json.dumps({z.name: {"url": z.as_uri(), "sha256": unit.file_hash(z)}}))
        os.environ["CORE_RECORDS"] = (self.t / "records.json").as_uri()
        self.addCleanup(os.environ.pop, "CORE_RECORDS")

    def test_an_include_adds_its_files(self):
        self.include({"loader.aarch64": b"\x7fELF loader", "lib/x.so": "x"})
        self.push(**{"build.toml": 'include = ["loader-1.0"]\n'})
        a = build.build(unit.Port("mygame", self.repo), self.t / "a")
        z = zipfile.ZipFile(self.t / "a/mygame.zip")
        self.assertEqual(z.read("mygame/loader.aarch64"), b"\x7fELF loader")
        self.assertIn("mygame/lib/x.so", z.namelist())
        self.assertEqual((a["includes"], a["supplied"], a["built"]), (["loader-1.0"], [], []))

    def test_an_include_and_a_copy_of_your_own(self):
        self.include({"loader.aarch64": "x"})
        self.push(**{"build.toml": 'include = ["loader-1.0"]\n', "mygame/loader.aarch64": "mine"})
        with self.assertRaisesRegex(unit.Problem, "delete mygame/loader.aarch64"):
            build.build(unit.Port("mygame", self.repo), self.t / "a")

    def test_an_include_nobody_has(self):
        self.include({"x": "x"})
        self.push(**{"build.toml": 'include = ["loader-2.0"]\n'})
        with self.assertRaisesRegex(unit.Problem, "no include called loader-2.0"):
            build.build(unit.Port("mygame", self.repo), self.t / "a")

    def test_a_version_of_an_include_never_changes(self):
        def make(rev):
            write(self.repo / "includes/loader-1.0", {"include.json": '{"name": "Loader", "arch": ["aarch64"]}', "build.sh": "true", "build.toml": f'[source.x]\ngit = "https://github.com/a/b"\nrev = "{rev * 40}"\n'})
            return self.push()
        go = lambda c, root: send.bring_in(root, {"repo": REPO, "commit": c}, "includes", "loader-1.0")[0]
        first = make("a")
        u = go(first, self.core)
        self.assertEqual(unit.problems(u, self.core, True), [])
        shutil.copytree(self.core, self.t / "pr")
        again = go(make("b"), self.t / "pr")
        self.assertIn("changes a version that ports already use", str(unit.problems(again, self.core, True)))

    def test_our_copy_of_the_script_ships(self):
        u, _ = self.send(self.push())
        (u.path / "My Game.sh").write_text("ours")
        build.build(u, self.t / "a")
        self.assertEqual(zipfile.ZipFile(self.t / "a/mygame.zip").read("My Game.sh"), b"ours")

    def test_unsafe_zips(self):
        for name, attr in (("../x", 0), ("/x", 0), ("a/../../x", 0), ("C:/x", 0), ("link", 0o120777 << 16)):
            z = self.t / "bad.zip"
            with zipfile.ZipFile(z, "w") as w:
                i = zipfile.ZipInfo(name); i.external_attr = attr
                w.writestr(i, "x")
            with self.assertRaises(unit.Problem, msg=name):
                build.safe_zip(z)

    def test_links_in_a_ports_repo(self):
        self.push()
        os.symlink("/etc/passwd", self.repo / "ports/mygame/mygame/link")
        c = self.push()
        u, _ = self.send(c)
        with self.assertRaises(unit.Problem):
            build.build(u, self.t / "a")

    def test_split_files_are_joined(self):
        self.push(**{"mygame/big.pak.part.001": b"ab", "mygame/big.pak.part.002": b"cd"})
        build.build(unit.Port("mygame", self.repo), self.t / "a")
        self.assertEqual(zipfile.ZipFile(self.t / "a/mygame.zip").read("mygame/big.pak"), b"abcd")


class Backup(Case):
    def test_a_repo_that_disappears(self):
        c = self.push(**{"build.toml": f'[source.engine]\ngit = "{REPO}"\nrev = "{self.push()}"\n'})
        u, _ = self.send(c)
        keep = self.t / "keep"
        new, lost = backup.backup(keep, self.core)
        self.assertEqual((len(new), lost), (2, []))  # the port's commit, and the source its recipe compiles
        self.assertEqual(backup.backup(keep, self.core), ([], []))
        self.assertEqual(backup.gone(self.core), [])
        before = u.build_hash()
        shutil.rmtree(self.repo)
        self.assertEqual(backup.gone(self.core), [f"ports/mygame: {REPO}"])
        self.assertEqual(backup.backup(keep, self.core), ([], []))
        # put back somewhere else: same commit, so it can be built again
        new_home = self.t / "someone/rescued"
        subprocess.run(["git", "init", "-q", "--bare", str(new_home)], check=True)
        subprocess.run(["git", "-C", str(new_home), "config", "uploadpack.allowAnySHA1InWant", "true"], check=True)
        subprocess.run(["git", "-C", str(keep / "repos/github.com/someone/my-ports.git"), "push", "-q", str(new_home), f"refs/kept/{c}:refs/heads/main"], check=True, capture_output=True)
        f = u.path / "source.toml"
        f.write_text(f.read_text().replace("my-ports", "rescued") + f'was = "{REPO}"\n')
        self.assertTrue((build.whole(u, self.t / "w").path / "mygame/data.bin").is_file())
        self.assertEqual(u.build_hash(), before)
        self.assertEqual(unit.problems(u, self.core, True), [])


class Listing(Case):
    def release(self, records, built, tag):
        return listing.make(self.core, records, built, tag, "https://x", tag[:10], self.t / tag)

    def test_a_release(self):
        u, _ = self.send(self.push())
        records = {}
        self.assertEqual(self.release(records, {}, "2026-01-01_1")["waiting"], ["ports/mygame"])
        self.assertNotIn("mygame.zip", json.loads((self.t / "2026-01-01_1/ports.json").read_text())["ports"])
        about = build.build(u, self.t / "a")
        self.assertEqual(self.release(records, {u.id: (self.t / "a", about)}, "2026-01-02_1")["zips"], ["mygame.zip"])
        was = dict(records["mygame.zip"])
        (u.path / "screenshot.jpg").write_bytes(b"new")
        done = self.release(records, {}, "2026-01-03_1")
        self.assertEqual((done["zips"], done["waiting"], records["mygame.zip"]), ([], [], was))
        self.assertEqual(sorted(done["listing"]), ["gameinfo.zip", "images.000.zip", "images.zip"])
        self.assertEqual(self.release(records, {}, "2026-01-04_1")["listing"], [])
        # a merge without a tested zip: people keep what they have
        (u.path / "My Game.sh").write_text("changed")
        self.assertEqual(self.release(records, {}, "2026-01-05_1")["waiting"], ["ports/mygame"])
        self.assertEqual(records["mygame.zip"], was)

    def test_a_zip_that_was_swapped(self):
        u, _ = self.send(self.push())
        about = build.build(u, self.t / "a")
        (self.t / "a/mygame.zip").write_bytes(b"something else")
        with self.assertRaises(unit.Problem):
            self.release({}, {u.id: (self.t / "a", about)}, "2026-01-01_1")


class Checking(Case):
    def messages(self, root, entry=False):
        return " | ".join(f"{f} {m}" for _, f, m, _ in unit.problems(unit.Port("mygame", root), self.core, entry))

    def test_clean(self):
        u, _ = self.send(self.push())
        self.assertEqual(self.messages(self.repo), "")
        self.assertEqual(self.messages(self.core, True), "")

    def test_what_people_get_wrong(self):
        self.push(**{"notes.txt": "x", "build.toml": '[source.a]\ngit = "https://github.com/a/b"\nrev = "main"\n', "extra/x": "x"})
        m = self.messages(self.repo)
        for want in ("notes.txt doesn't belong", "[source.a] isn't pinned", "extra/ isn't in port.json"):
            self.assertIn(want, m)
        u, _ = self.send(self.push())
        write(u.path, {"mygame/x": "x", "source.toml": 'repo = "https://evil.example/x"\ncommit = "main"\n'})
        m = self.messages(self.core, True)
        self.assertIn("mygame/ belongs in a ports repo", m)
        self.assertIn("doesn't say where the port is", m)

    def test_a_taken_name(self):
        self.push()
        write(self.core / "ports/other", {"port.json": json.dumps({**INFO, "name": "other.zip"})})
        self.assertIn("already belongs to other", self.messages(self.repo))


class Robot(unittest.TestCase):
    unit = {"id": "ports/mygame", "zip": "changed", "build_hash": "h", "findings": []}

    def test_whose_turn_it_is(self):
        s = {"units": [self.unit], "errors": 1, "builds": {}, "sha": "x"}
        step = lambda *labels: ci.next_step(s, labels)[:2]
        self.assertEqual(step(), ("failure", "1 thing to fix"))
        s["errors"] = 0
        self.assertIn("build label", step("tested")[1])
        self.assertEqual(step("build"), ("pending", "Building the zip"))
        self.assertEqual(ci.next_step({**s, "failed": "link"}, [])[:2], ("failure", "The build failed"))
        s["builds"] = {"ports/mygame": {"build_hash": "an older one"}}
        self.assertEqual(step("tested")[0], "pending")
        s["builds"]["ports/mygame"]["build_hash"] = "h"
        self.assertEqual(step("build"), ("pending", "Waiting for testing"))
        self.assertEqual(step("build", "tested")[0], "success")
        s["units"] = [{**self.unit, "zip": None}]
        self.assertEqual(step(), ("success", "Ready to approve: no new zip needed"))

    def test_putting_the_label_back_makes_a_new_zip(self):
        built = {"ports/mygame": {"build_hash": "h", "asked": "10:00"}}
        self.assertEqual(ci.unbuilt([self.unit], {"asked": "10:00", "builds": built}), [])
        self.assertEqual(ci.unbuilt([self.unit], {"asked": "10:05", "builds": built}), ["ports/mygame"])

    def test_an_old_label_never_builds_new_code(self):
        said = lambda h: {"sha": "x", "units": [{**self.unit, "build_hash": h}]}
        self.assertEqual(ci.unread([self.unit], said("h")), [])
        self.assertEqual(ci.unread([self.unit], said("what it was before")), ["ports/mygame"])
        self.assertEqual(ci.unread([self.unit], {}), ["ports/mygame"])
        self.assertEqual(ci.unread([{**self.unit, "build_hash": None}], said(None)), ["ports/mygame"])
        self.assertEqual(ci.unread([{**self.unit, "zip": None}], {}), [])

    def test_other_peoples_text(self):
        self.assertNotIn("@crew", gh.plain("@crew <!-- core: {} --> <img src=x>"))
        self.assertNotIn("<!--", gh.plain("<!-- core: {} -->"))
        facts = {"a": "x --> <!-- y"}
        self.assertEqual(gh.hidden("text " + gh.hide(facts) + " more", "core"), facts)

    def test_words(self):
        self.assertEqual(check.words([]), "nothing to fix")
        self.assertEqual(check.words([{"level": "ERROR"}, {"level": "WARN"}, {"level": "WARN"}]), "1 error and 2 warnings")


if __name__ == "__main__":
    unittest.main()
