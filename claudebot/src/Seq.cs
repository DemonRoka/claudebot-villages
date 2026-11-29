using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// A chain of works as one job: steps=[{"do":"chop",...},{"do":"pickup",...},{"do":"store",...}] run one after another,
    /// with one result at the end (each step's own result in it). The bot's brain gives a whole errand in one order and is
    /// woken once, when it is over, instead of after every step (claudebot/macros.py builds such chains). A step that fails
    /// ends the chain unless the step says "optional": true (or the order "stop": false); "say", "emote" and "tell" steps
    /// are words and gestures in between.
    ///
    /// Two step flags for what must not be left half done (20.11 «Проба» e245, a cellar's lid of mud bricks):
    /// "always": true — the step runs even after an earlier one ended the chain (out of the cellar and the lid put back
    /// after a take that failed); "ifClear": [x1,y1,z1,x2,y2,z2] — the step runs only while no one stands in that box, this
    /// bot too (the lid is never put back on someone inside: Ульяна shut it on Гостомысл, who had just walked down, and
    /// he stayed walled in).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        IEnumerable<object> SeqSkill(JObject o)
        {
            var steps = o["steps"] as JArray;
            if (steps == null || steps.Count == 0) throw new TaskFail("steps=[{\"do\":\"…\",…},…]");
            if (steps.Count > 40) throw new TaskFail("at most 40 steps in a chain");
            bool stopOnFail = (bool?)o["stop"] ?? true;
            string label = (string)o["label"];
            var notes = new List<string>();
            // Legs that find no way on, one after another, from where the bot stands (22.10 e455: Клод in a working 8
            // blocks under the land, «иду перегонами» — every one of ten legs «no path» from the same place, the chain
            // walked them all and was given again): the second ends the chain, with how to get out.
            Vec3d stuckAt = null;
            int noWay = 0;
            // tally={what, n}: a fetch of n things, maybe from several stores (25.10 e491 Михаил: «restock pickaxe-iron n=4»
            // took the one pickaxe of the nearest chest, said nothing of the other three, and he told the player «три кирки
            // отдал»). The steps marked rest=true take what is still short (and are skipped once there is enough); the end
            // says «took k of n», and nothing at all fails the chain.
            JObject tally = o["tally"] as JObject;
            System.Func<ItemStack, bool> tallyMatch = tally != null ? Matcher((string)tally["what"]) : null;
            int tallyWant = tally != null ? Math.Max(1, (int?)tally["n"] ?? 1) : 0;
            int tallyStart = tally != null ? CountCarried(tallyMatch) : 0;
            // The chain's end by a failed step, kept while the steps marked "always" still run; thrown after them.
            string endReason = null, endNext = null;
            bool ended = false;
            for (int i = 0; i < steps.Count; i++)
            {
                var st = steps[i] as JObject;
                if (st == null) throw new TaskFail("step " + (i + 1) + " is not an order");
                string verb = (string)st["do"] ?? "";
                bool optional = (bool?)st["optional"] ?? false;
                string tag = (i + 1) + "." + verb;
                if (ended && !((bool?)st["always"] ?? false)) continue;
                if (st["ifClear"] is JArray clearBox)
                {
                    string inside = BodiesIn(clearBox);
                    if (inside != null)
                    {
                        notes.Add(tag + ": " + (optional ? "skipped" : "FAILED") + " (" + inside + " inside " + BoxText(clearBox)
                            + " — not done on them)");
                        if (!optional && stopOnFail && !ended)
                        {
                            if (i + 1 < steps.Count) notes.Add("the rest (" + (steps.Count - i - 1) + " steps) not done");
                            ended = true;
                            endReason = "blocked";
                        }
                        continue;
                    }
                }
                // Words and gestures between the works.
                if (verb == "say" || verb == "emote")
                {
                    if (verb == "say") SayStep(st, tag, notes);         // to=place: in the place's chat (PlaceChat.cs)
                    else Emote((string)st["what"] ?? "nod", (double?)st["sec"] ?? 1.5);
                    continue;
                }
                if (verb == "seq") throw new TaskFail("no chain inside a chain");
                if (verb == "tell" && TellOrder(st)) continue;      // near enough: said at once
                if (tally != null && ((bool?)st["rest"] ?? false))
                {
                    int short_ = tallyWant - (CountCarried(tallyMatch) - tallyStart);
                    if (short_ <= 0)
                    {
                        notes.Add(tag + ": skipped (enough already)");
                        continue;
                    }
                    if (verb == "take") st["n"] = short_;
                }
                IEnumerable<object> sub;
                string fail = null, reason = null;
                try
                {
                    sub = Skill(verb, st);
                }
                catch (TaskFail f)
                {
                    sub = null;
                    fail = f.Message;
                    reason = f.Reason;
                }
                if (sub != null)
                {
                    job.Status = "";
                    Progress((label != null ? label + ": " : "") + "step " + (i + 1) + " of " + steps.Count + ": " + verb);
                    IEnumerator<object> it = sub.GetEnumerator();
                    try
                    {
                        while (true)
                        {
                            try
                            {
                                if (!it.MoveNext()) break;
                            }
                            catch (TaskFail f)
                            {
                                fail = f.Message;
                                reason = f.Reason;
                                break;
                            }
                            yield return it.Current;
                        }
                    }
                    finally
                    {
                        it.Dispose();       // the step's own finally blocks (stop walking, let go of the controls)
                    }
                }
                // Short notes (they go to the brain, every word costs): the bag only once, at the end; an optional step
                // that found nothing to do is just "skipped".
                // A survey's answer is the step's whole point: its «nearest: <kind> x y z, …» at the end is what the scouting
                // writes on the village's board (routine.record_survey) — clipped at 140 it never got there (24.11 «Тест-100»
                // e15: «…rock 1-3…», no find of reeds, clay or water on any of ten boards, the box store «не из чего»).
                string note = fail != null ? (optional ? "skipped (" + Clip(fail, 60) + ")" : "FAILED " + Clip(fail, 200))
                    : string.IsNullOrEmpty(job.Status) ? "done" : Clip(StripBag(job.Status), verb == "survey" ? 1200 : 140);
                notes.Add(tag + ": " + note);
                if (ended) continue;                // (a step marked always, after the end: its note, nothing more)
                if (fail != null && !optional && stopOnFail)
                {
                    if (i + 1 < steps.Count) notes.Add("the rest (" + (steps.Count - i - 1) + " steps) not done");
                    // The chain fails as its step did: the failed event's reason is that step's (Stuck.cs).
                    ended = true;
                    endReason = reason ?? FailReason(fail);
                    continue;
                }
                // A step that failed on the way while the chain goes on: a walk that failed all the same (Stuck.cs).
                if (fail != null && (reason ?? FailReason(fail)) == "no_path")
                {
                    NotePathFail();
                    if (stuckAt != null && bot.ServerPos.XYZ.DistanceTo(stuckAt) < 3) noWay++;
                    else
                    {
                        noWay = 1;
                        stuckAt = bot.ServerPos.XYZ.Clone();
                    }
                    if (noWay >= 2 && i + 1 < steps.Count && stopOnFail)
                    {
                        bool under = !SkyOver(BodyFeet(), false);
                        notes.Add("the rest (" + (steps.Count - i - 1) + " steps) not done: no way on from " + P(bot.ServerPos.XYZ) + " twice running"
                            + (under ? ", under the ground (no sky over me)" : ""));
                        endNext = "; next: " + (under ? "out from under the ground first — the way I came in (goto path=[[x,y,z],...] of its points), or unstuck; then the walk"
                            : "unstuck, or another route");
                        ended = true;
                        endReason = "no_path";
                        continue;
                    }
                }
                else if (fail == null && (verb == "goto" || verb == "travel" || verb == "ride")) noWay = 0;
            }
            if (ended)
                throw new TaskFail((label != null ? label + ": " : "") + string.Join(" | ", notes) + "; " + CarriedText() + (endNext ?? ""), endReason);
            if (tally != null)
            {
                int got = CountCarried(tallyMatch) - tallyStart;
                string what = (string)tally["what"];
                string sum = got <= 0 ? "took nothing of " + tallyWant + " " + what
                    : "took " + got + " of " + tallyWant + " " + what + (got < tallyWant ? " (" + (tallyWant - got) + " short: no more where I looked)" : "");
                notes.Insert(0, sum);
                if (got <= 0)
                    throw new TaskFail((label != null ? label + ": " : "") + string.Join(" | ", notes) + "; " + CarriedText(), "no_item");
            }
            job.Status = (label != null ? label + ": " : "") + string.Join(" | ", notes) + "; " + CarriedText();
        }

        /// <summary>
        /// Who stands in the box [x1,y1,z1,x2,y2,z2] (block cells, both ends in): «I myself», the players and the other bots
        /// whose feet are in it; null when no one (or the box is not six numbers).
        /// </summary>
        string BodiesIn(JArray b)
        {
            if (b == null || b.Count < 6) return null;
            int x1, y1, z1, x2, y2, z2;
            try
            {
                x1 = Math.Min((int)b[0], (int)b[3]); x2 = Math.Max((int)b[0], (int)b[3]);
                y1 = Math.Min((int)b[1], (int)b[4]); y2 = Math.Max((int)b[1], (int)b[4]);
                z1 = Math.Min((int)b[2], (int)b[5]); z2 = Math.Max((int)b[2], (int)b[5]);
            }
            catch (Exception) { return null; }
            System.Func<Vec3d, bool> inBox = p => p.X >= x1 && p.X < x2 + 1 && p.Y >= y1 - 0.5 && p.Y < y2 + 1 && p.Z >= z1 && p.Z < z2 + 1;
            var who = new List<string>();
            if (bot != null && bot.Alive && inBox(bot.ServerPos.XYZ)) who.Add("I myself");
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
                if (pl.Entity != null && pl.Entity.Alive && inBox(pl.Entity.ServerPos.XYZ)) who.Add(pl.PlayerName);
            var mid = new Vec3d((x1 + x2 + 1) / 2.0, (y1 + y2 + 1) / 2.0, (z1 + z2 + 1) / 2.0);
            float hr = (float)(Math.Max(x2 - x1, z2 - z1) / 2.0 + 2), vr = (float)((y2 - y1) / 2.0 + 3);
            foreach (Entity e in sapi.World.GetEntitiesAround(mid, hr, vr, x => x is EntityPlayerBot && x.Alive && x != bot))
                if (inBox(e.ServerPos.XYZ)) who.Add(e.GetName() ?? "a bot");
            return who.Count == 0 ? null : string.Join(", ", who.ToArray());
        }

        static string BoxText(JArray b)
        {
            try { return (int)b[0] + " " + (int)b[1] + " " + (int)b[2] + ".." + (int)b[3] + " " + (int)b[4] + " " + (int)b[5]; }
            catch (Exception) { return "the box"; }
        }

        static string Clip(string s, int n) => s == null || s.Length <= n ? s : s.Substring(0, n) + "…";

        /// <summary>A step's result without the bag and hands it lists (the chain says them once, at its end).</summary>
        static string StripBag(string s)
        {
            if (s == null) return s;
            foreach (string mark in new[] { "; in hand ", "; bag: ", " (in hand ", " (bag: " })
            {
                int k = s.IndexOf(mark, StringComparison.Ordinal);
                if (k > 0) s = s.Substring(0, k);
            }
            return s;
        }
    }
}
