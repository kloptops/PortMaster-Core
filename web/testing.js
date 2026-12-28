// What the testing pages share. Every port in testing is a GitHub issue that the robot writes; everything there is to know about it is in there, out of sight.
export const make = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids.flat().filter(k => k != null && k !== false)); return e };
export const $ = s => document.querySelector(s);
const BOT = "github-actions[bot]", params = new URLSearchParams(location.search);
export const SAYS = { works: "Works", issues: "Works, with problems", broken: "Doesn't work", waiting: "Waiting for the porter", unsupported: "Not supported", none: "Not tested" };
export const SIGN = { works: "✓", issues: "!", broken: "✕", waiting: "…", unsupported: "–", none: "" };

export function ago(t) {
  const m = (Date.now() - new Date(t)) / 6e4, say = (n, w) => `${n} ${w}${n === 1 ? "" : "s"} ago`;
  return m < 2 ? "just now" : m < 90 ? say(Math.round(m), "minute") : m < 36 * 60 ? say(Math.round(m / 60), "hour") : say(Math.round(m / 1440), "day");
}

const read = i => {
  const m = i.user.login === BOT && !i.pull_request && (i.body || "").match(/<!-- thread: ([\s\S]*?) -->/);
  try { const s = m && JSON.parse(m[1]); return s && s.build ? { ...s, about: (s.about || "").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/[*_`]{1,3}(?=\S)|(?<=\S)[*_`]{1,3}/g, ""), number: i.number, open: i.state === "open", talk: i.talk } : null } catch { return null }
};

// {cat, threads, sample: true if they're made up, why: what to say about that}
export async function load() {
  const cat = await (await fetch("testing.json")).json(), api = `https://api.github.com/repos/${cat.repo}/issues`;
  let why = "";
  if (!params.has("sample")) {
    const r = await fetch(`${api}?labels=testing&state=open&per_page=100`, { cache: "no-cache" }).catch(() => null);
    if (r?.ok) return { cat, api, sample: false, threads: (await r.json()).map(read).filter(Boolean) };
    why = r?.status === 404 ? "The testing repo isn't there yet." : "GitHub didn't answer. Try again in a few minutes.";
  }
  const list = (await (await fetch("testing-sample.json")).json()), last = Math.max(...list.flatMap(i => [...i.body.matchAll(/2000-01-\d\dT[\d:]+Z/g)].map(m => +new Date(m[0]))));
  const move = t => new Date(Date.now() - 18e5 - (last - new Date(t))).toISOString();  // the story ends half an hour ago
  const threads = list.map(i => read({ ...i, body: i.body.replace(/2000-01-\d\dT[\d:]+Z/g, move), talk: i.talk.map(c => ({ ...c, created_at: move(c.created_at) })) }));
  return { cat, api, sample: true, why, threads };
}

export const talk = async (d, t) => t.talk || (await (await fetch(`${d.api}/${t.number}/comments?per_page=100`)).json()).filter(c => c.user.login !== BOT);

// Opens GitHub with an issue that's filled in already. With the examples it only shows what would be sent.
export function ask(d, title, ...lines) {
  const body = lines.filter(l => l != null).join("\n");
  if (d.sample) {
    const box = make("dialog", { className: "sheet" }, make("h2", {}, "This is where GitHub opens"), make("p", {}, "With this filled in. You press the green button there, and the robot does the rest."),
      make("pre", {}, `${title}\n\n${body}`), make("p", { className: "hint" }, "These ports are examples, so nothing is sent."), make("form", { method: "dialog" }, make("button", { className: "do" }, "Close")));
    document.body.append(box); box.addEventListener("close", () => box.remove()); box.showModal();
    return;
  }
  d.asked = true;
  open(`https://github.com/${d.cat.repo}/issues/new?` + new URLSearchParams({ title, body: body + "\n\n---\nPress the green button. The robot does the rest and closes this." }), "_blank", "noopener");
}

export const notice = d => d.sample && make("p", { className: "notice" }, make("b", {}, "These are examples. "), d.why ? d.why + " " : "", "The people and reports are made up. ", !d.why && make("a", { href: location.pathname.split("/").pop() }, "Show the real ones"));
export const keep = d => d.sample && params.has("sample") ? "?sample" : "";

export function screenFor(cat, size) {
  if (cat.screens.some(s => s.name === size)) return size;
  const [w, h] = (size || "").toLowerCase().replace("×", "x").split("x").map(Number);
  return w * h > 640 * 480 ? cat.screens.at(-1).name : null;
}
export const mine = { get list() { try { return JSON.parse(localStorage.devices || "[]") } catch { return [] } }, set list(v) { try { localStorage.devices = JSON.stringify(v) } catch {} } };
