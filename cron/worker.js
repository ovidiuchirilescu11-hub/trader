// trader-cron: starts the GitHub Actions jobs on time.
//
// GitHub's own scheduler skipped almost every run of this repo. On 2026-12-09/10 it ran the radar once in 21 hours and
// never ran the nightly deep job. A Cloudflare cron trigger is punctual, so this worker dispatches the jobs instead
// (workflow_dispatch). The workflows themselves no longer have a schedule.
//
// The jobs share the GitHub concurrency group trader-state. It holds one running run and ONE waiting run; a newer run
// replaces (cancels) the one that waits. deep starts at 21:20 on weekdays. If the 21:07 radar were still going then,
// deep would wait, and a radar at 21:22 would cancel it. So after the 21:07 radar (12 minutes at most) nothing else
// starts on a weekday until 23:07; crypto (every 4 hours at :05) has no slot there either. deep does not run at the
// weekend, so the radar runs all day.
//
// dayplan.yml (Planul zilei) rides on the radar's cron: on weekdays it also starts at 08:37 Berlin time (the Europe plan)
// and at 09:07 New York time (the US plan), minutes the radar's cron has in every hour. The local clock of each zone
// decides (Intl, so each zone's own daylight saving applies: the two change on different dates, and for a few weeks of a
// year Berlin and New York are 5 hours apart instead of 6). It has a concurrency group of its own (trader-dayplan), so it
// never waits for, or replaces, a run of trader-state, and none of its times is in the deep window above.

// The repository the workflows live in comes from the worker's secret GH_REPO ("owner/name"), like GH_TOKEN: this file is in a
// public repository and carries neither.
// Keep in step with [triggers] crons in wrangler.toml (worker.test.mjs checks it). No day-of-week fields: the weekday
// rules are here in code, in UTC.
export const CRONS = ["7,22,37,52 * * * *", "20 21 * * *", "5 */4 * * *"];

// The wall-clock times (in their own zone, on weekdays) at which dayplan.yml starts.
export const DAYPLAN_TIMES = [
  { zone: "Europe/Berlin", hour: 8, minute: 37 },
  { zone: "America/New_York", hour: 9, minute: 7 },
];

function dayplanDue(t) {
  return DAYPLAN_TIMES.some(({ zone, hour, minute }) => {
    const parts = Object.fromEntries(
      new Intl.DateTimeFormat("en-US", { timeZone: zone, weekday: "short", hour: "numeric", minute: "numeric", hourCycle: "h23" })
        .formatToParts(t).map((part) => [part.type, part.value]));
    return ["Mon", "Tue", "Wed", "Thu", "Fri"].includes(parts.weekday) && Number(parts.hour) === hour && Number(parts.minute) === minute;
  });
}

export function due(cron, scheduledTime) {
  const t = new Date(scheduledTime);
  const day = t.getUTCDay(), hour = t.getUTCHours(), minute = t.getUTCMinutes();
  const weekday = day >= 1 && day <= 5;
  if (cron === CRONS[0]) {
    const workflows = weekday && (hour === 22 || (hour === 21 && minute !== 7)) ? [] : ["radar.yml"];
    if (dayplanDue(t)) workflows.push("dayplan.yml");
    return workflows;
  }
  if (cron === CRONS[1]) return weekday ? ["deep.yml"] : [];
  if (cron === CRONS[2]) return ["crypto.yml"];
  return [];
}

/** The repository from env.GH_REPO ("owner/name"); throws before anything is dispatched when it is missing or malformed. */
function repoOf(env) {
  const repo = typeof env?.GH_REPO === "string" ? env.GH_REPO.trim() : "";
  if (!repo) throw new Error("GH_REPO missing");
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repo)) throw new Error("GH_REPO must look like owner/name");
  return repo;
}

async function dispatch(env, repo, workflow) {
  const url = `https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`;
  const init = {
    method: "POST",
    headers: {
      authorization: `Bearer ${env.GH_TOKEN}`,
      accept: "application/vnd.github+json",
      "x-github-api-version": "2022-11-28",
      "user-agent": "trader-cron",
      "content-type": "application/json",
    },
    body: JSON.stringify({ ref: "main" }),
  };
  const pause = env.RETRY_MS ?? 5000;
  for (let attempt = 1; ; attempt++) {
    const response = await fetch(url, init);
    if (response.status === 204) return;
    const retry = response.status >= 500 || response.status === 429;
    if (!retry || attempt === 3) throw new Error(`${workflow}: GitHub answered ${response.status}`);
    await new Promise((resolve) => setTimeout(resolve, pause * attempt));
  }
}

export default {
  async scheduled(event, env) {
    const repo = repoOf(env);                    // a worker without its repository dispatches nothing, and says so loudly
    const errors = [];
    for (const workflow of due(event.cron, event.scheduledTime)) {
      try {
        await dispatch(env, repo, workflow);
      } catch (error) {
        errors.push(String(error.message || error));
      }
    }
    if (errors.length) throw new Error(errors.join("; "));
  },
  async fetch() {
    return new Response("Not found", { status: 404 });
  },
};
