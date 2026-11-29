using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Orders and the job runner. Quick orders (say, stop, map, ...) are answered at once with state "ok".
    /// Work orders become jobs: a skill coroutine (Skills.cs) that yields a number of seconds to wait or null
    /// for the next tick, and throws TaskFail when it cannot go on. One job runs at a time; an order replaces
    /// the current one unless it says "queue": true. Each job reports accepted, started, then done or failed.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        void Order(string id, string verb, JObject o)
        {
            // Dead for good (Permadeath.cs): it does nothing more — a «spawn» would make a second body; only the manager's
            // «revive» (the admin) brings it back.
            if (def.Dead && verb != "ping") throw new TaskFail(botName + " is dead (permadeath); only the admin can bring " + G("him", "her") + " back", "dead");
            // Any order can carry a line to say as it starts: one round trip less for Claude.
            if (verb != "say" && o["say"] != null && bot != null) Say((string)o["say"]);
            switch (verb)
            {
                case "receive":
                    Emit(TaskEv(id, verb, "ok", ReceiveOrder(o)));
                    return;
                case "emote":
                    NeedBot();
                    Emote(What(o, "wave"), (double?)o["sec"] ?? 2.0);
                    Emit(TaskEv(id, verb, "ok", null));
                    return;
                case "ping":
                    Emit(TaskEv(id, verb, "ok", Version + (bot == null ? ", no bot" : ", bot " + bot.EntityId)));
                    return;
                case "say":                 // privately to= or to whom the line calls by name, else aloud near the bot (ClaudeBot.Say)
                    Emit(TaskEv(id, verb, "ok", Say((string)o["text"], NamesArg(o["to"]) ?? NamesArg(o["player"]))));
                    return;
                case "hear":                // a line to the bot from the admin panel, as a player's (Talk.cs)
                    Emit(TaskEv(id, verb, "ok", HearFromPanel(o)));
                    return;
                case "tell":                // privately to a player or a bot, at once (Talk.cs); walk=true and far: a job, it walks up first
                    if (TellOrder(o))
                    {
                        Emit(TaskEv(id, verb, "ok", toldNote));
                        return;
                    }
                    break;
                case "deal":                // trade and hire (Deals.cs)
                    Emit(TaskEv(id, verb, "ok", DealOrder(o)));
                    return;
                case "trade":
                    Emit(TaskEv(id, verb, "ok", TradeOrder(o)));
                    return;
                case "rep":
                    Emit(TaskEv(id, verb, "ok", RepOrder(o, id)));
                    return;
                case "clayforms":           // the begun clay forms standing around (Clay.cs)
                    Emit(TaskEv(id, verb, "ok", ClayFormsOrder(o)));
                    return;
                case "stock":               // what lies in the stores around (Infra.cs)
                    Emit(TaskEv(id, verb, "ok", StockOrder(o)));
                    return;
                case "fishspot":
                    Emit(TaskEv(id, verb, "ok", FishSpotOrder(o)));
                    return;
                case "traders":             // the game's traders around and remembered, their goods and prices (Traders.cs)
                    Emit(TaskEv(id, verb, "ok", TradersOrder(o)));
                    return;
                case "mark":                // marks on a player's world map: put, read theirs, take own back (MapMarks.cs)
                    Emit(TaskEv(id, verb, "ok", MarkOrder(o)));
                    return;
                case "stop":
                    string heldStop = HeldBy(id, (string)o["target"]);
                    if (heldStop != null) throw new TaskFail(heldStop, "busy");
                    if (o["target"] != null)
                    {
                        string target = (string)o["target"];
                        if (job != null && job.Id == target) FinishJob("stopped", "stopped by order " + id);
                        BotJob[] pending = queue.ToArray();
                        queue.Clear();
                        foreach (BotJob queuedJob in pending)
                            if (queuedJob.Id == target) {
                                Emit(TaskEv(queuedJob.Id, queuedJob.Verb, "stopped", "stopped by order " + id));
                                DealJobEnded(queuedJob.Id, "stopped", "stopped by order " + id);
                            } else queue.Add(queuedJob);
                    }
                    else StopAll("stopped by order " + id);
                    Emit(TaskEv(id, verb, "ok", null));
                    return;
                case "spawn":
                    Emit(TaskEv(id, verb, "ok", Spawn(o)));
                    return;
                case "despawn":
                    Emit(TaskEv(id, verb, "ok", Despawn()));
                    return;
                case "place":
                    PlaceOrder(id, o, 0);       // answers itself, once the place is loaded
                    return;
                case "tp":
                    Emit(TaskEv(id, verb, "ok", Teleport(o)));
                    return;
                case "spawnpoint" when o["x"] != null && o["z"] != null:    // the admin's: at once, the work goes on (Hunger.cs)
                    Emit(TaskEv(id, verb, "ok", SetSpawnPoint(o, id)));
                    return;
                case "name":
                    Emit(TaskEv(id, verb, "ok", Rename((string)o["text"])));
                    return;
                case "map":
                    Emit(TaskEv(id, verb, "ok", MapOrder(o)));
                    return;
                case "inspect":
                    Emit(TaskEv(id, verb, "ok", InspectOrder(o)));
                    return;
                case "invmove":             // the admin panel moves an item between two of the bot's places (State.cs)
                    Emit(TaskEv(id, verb, "ok", PanelMove(o)));
                    return;
                case "find":
                    Emit(TaskEv(id, verb, "ok", FindOrder(o)));
                    return;
                case "doorspot":            // where a door from the bag would go: the doorway found (DoorBed.cs)
                    Emit(TaskEv(id, verb, "ok", DoorSpotOrder(o)));
                    return;
                case "bedspot":             // where a bed would go in the room (DoorBed.cs)
                    Emit(TaskEv(id, verb, "ok", BedSpotOrder(o)));
                    return;
                case "see":                 // what the bot sees from where it stands, as a player would (Vision.cs)
                    Emit(TaskEv(id, verb, "ok", SeeOrder(o)));
                    return;
                case "senses":              // what the body feels and sees now, and its notices: for testing (Senses.cs)
                    Emit(TaskEv(id, verb, "ok", SensesOrder(o)));
                    return;
                case "finds":               // the remembered finds of ore (Ores.cs)
                    Emit(TaskEv(id, verb, "ok", FindsOrder(o)));
                    return;
                case "scan":
                    Emit(TaskEv(id, verb, "ok", ScanOrder(o)));
                    return;
                case "pathcheck":
                    Emit(TaskEv(id, verb, "ok", PathCheckOrder(o)));
                    return;
                case "look":
                    NeedBot();
                    // At someone: turns to them and keeps looking for a while; at a place: looks there and stays so.
                    Entity seen = o["player"] != null ? Someone((string)o["player"]) : null;
                    if (seen != null) Attend(seen, (double?)o["sec"] ?? 10);
                    else
                    {
                        attention = null;
                        FaceTowards(TargetOf(o, true));
                    }
                    Emit(TaskEv(id, verb, "ok", null));
                    return;
                case "debugitem":
                case "debugblock":
                case "debugsat":
                case "debughp":
                case "debugkill":
                case "debugdoor":
                case "debugdeal":
                case "debugcoll":
                case "debugfruit":
                case "debugbeast":
                case "debugrain":
                case "debuglag":
                case "debugwary":
                    // Items and blocks out of nothing are for testing only: allowed where claudebot-debug.txt exists.
                    if (!File.Exists(Path.Combine(GamePaths.DataPath, "claudebot-debug.txt"))) throw new TaskFail("debug orders are off on this server");
                    string res;
                    if (verb == "debugitem") res = DebugItem(o);
                    else if (verb == "debugblock") res = DebugBlock(o);
                    else if (verb == "debugdoor")
                    {
                        Vec3d dv = TargetOf(o);
                        var dp = new BlockPos((int)Math.Floor(dv.X), (int)Math.Floor(dv.Y), (int)Math.Floor(dv.Z), 0);
                        bool was;
                        if (!IsDoor(dp, out was)) throw new TaskFail("no door at " + P(dp));
                        SetDoor(dp, (bool?)o["open"] ?? !was);
                        bool now;
                        IsDoor(dp, out now);
                        res = "the door at " + P(dp) + " is " + (now ? "open" : "shut");
                    }
                    else if (verb == "debugdeal") res = DebugPay((int?)o["deal"] ?? 0);
                    else if (verb == "debugcoll") res = DebugColl(o);
                    else if (verb == "debugfruit")
                    {
                        // A fruit tree's part ripe at once (Forage.cs: forage what=fruit), as the season would make it.
                        Vec3d fv = TargetOf(o);
                        var fpos = new BlockPos((int)Math.Floor(fv.X), (int)Math.Floor(fv.Y), (int)Math.Floor(fv.Z), 0);
                        var fbe = sapi.World.BlockAccessor.GetBlockEntity(fpos) as BlockEntityFruitTreePart;
                        if (fbe == null) throw new TaskFail("no fruit tree part at " + P(fpos));
                        fbe.FoliageState = EnumFoliageState.Ripe;
                        fbe.MarkDirty(true);
                        res = "ripe now: " + fbe.TreeType + " " + fbe.PartType + " at " + P(fpos);
                    }
                    else if (verb == "debugbeast") res = DebugBeast(o);
                    else if (verb == "debugwary") res = DebugWary(o);       // a wary village's misdeed or drive-off (Wary.cs)
                    else if (verb == "debugrain")
                    {
                        // The weather of a test (the game's `/weather setprecip`, which wants a player): n=0..1 rain from now
                        // on, n=-1 no clouds, off=true back to the game's own weather.
                        var ws = sapi.ModLoader.GetModSystem<WeatherSystemBase>();
                        if (ws == null) throw new TaskFail("no weather system");
                        if ((bool?)o["off"] ?? false) ws.OverridePrecipitation = null;
                        else ws.OverridePrecipitation = (float?)o["n"] ?? 1f;
                        Vec3d at = bot != null ? bot.ServerPos.XYZ : new Vec3d();
                        res = "precipitation override " + (ws.OverridePrecipitation.HasValue ? ws.OverridePrecipitation.Value.ToString() : "off")
                            + "; falls here now " + ws.GetPrecipitation(at);
                    }
                    else if (verb == "debuglag")
                    {
                        // An overloaded server's late ticks for a test (Брод 07.11: 0.6–3 s ticks, many physics steps at once):
                        // the server thread held ms each tick for seconds (DebugLag).
                        lagMs = Math.Max(0, Math.Min(3000, (int?)o["ms"] ?? 700));
                        lagUntil = Seconds + Math.Max(0, Math.Min(600, (double?)o["seconds"] ?? 60));
                        res = "ticks held " + lagMs + " ms for " + N(lagUntil - Seconds) + " s";
                    }
                    else if (verb == "debugsat")
                    {
                        NeedBot();
                        if (Hunger == null) throw new TaskFail("the bot has no hunger");
                        Hunger.Saturation = (float?)o["n"] ?? 100f;
                        res = "saturation " + Hunger.Saturation + "/" + Hunger.MaxSaturation;
                    }
                    else if (verb == "debughp")         // a wound to heal (Wounds.cs HealSkill, e174)
                    {
                        NeedBot();
                        var hp = bot.WatchedAttributes.GetTreeAttribute("health");
                        if (hp == null) throw new TaskFail("the bot has no health");
                        hp.SetFloat("currenthealth", Math.Min((float?)o["n"] ?? 5f, hp.GetFloat("maxhealth")));
                        bot.WatchedAttributes.MarkPathDirty("health");
                        res = "health " + hp.GetFloat("currenthealth") + "/" + hp.GetFloat("maxhealth");
                    }
                    else
                    {
                        NeedBot();
                        bot.Die(EnumDespawnReason.Death, new DamageSource { Source = EnumDamageSource.Internal, Type = EnumDamageType.Hunger });
                        res = "killed";
                    }
                    Emit(TaskEv(id, verb, "ok", res));
                    return;
            }
            NeedBot();
            if (((bool?)o["ifidle"] ?? false) && (job != null || queue.Count > 0))
                throw new TaskFail("not idle: another order is already running or queued");
            if (!((bool?)o["queue"] ?? false))
            {
                string held = HeldBy(id, null);
                if (held != null) throw new TaskFail(held, "busy");
            }
            // Hands for the blooms while the helve works one (e283: «как с автомолотом и ручной ковкой на одном
            // станке»): a smith order of blooms during a helve batch is that batch's second hand, not its end.
            string merged = MergeIntoRunning(verb, o, id);
            if (merged != null)
            {
                Emit(TaskEv(id, verb, "ok", merged));
                return;
            }
            JObject orig = (JObject)o.DeepClone();
            IEnumerable<object> steps = Skill(verb, o);      // throws TaskFail for an unknown verb or bad arguments
            var j = new BotJob { Id = id, Verb = verb, Args = o, Orig = orig, Steps = steps.GetEnumerator() };
            bool q = (bool?)o["queue"] ?? false;
            // A long work that goes on from where it is (the helve's batch, a forging, a plan's building, a list dug or
            // mown) is paused for the new order and taken up again after it, not dropped (18.10 e283: Михаил's
            // «ковать вручную» replaced his helve job, the bloom on the hammer was left to cool; the player: «в любой
            // момент возможность прервать выполнение задания и заниматься параллельно»). replace=true: dropped as before.
            BotJob resume = q || ((bool?)o["replace"] ?? false) ? null : Resumption(verb, o);
            if (!q)
            {
                if (resume != null) PauseCurrent("paused for order " + id + " (" + verb + "): taken up again after it");
                else StopAll("replaced by order " + id);
            }
            if (resume != null)
            {
                queue.Insert(0, j);
                queue.Insert(1, resume);
            }
            else queue.Add(j);
            Emit(TaskEv(id, verb, "accepted", q && (job != null || queue.Count > 1) ? "queued"
                : resume != null ? "the " + resume.Verb + " work " + resume.Id + " waits and goes on after this" : null));
        }

        /// <summary>
        /// The overseer's and the admin's orders (ids o…, p…) hold the bot till their end: its own agent, think tree and
        /// routine (a…, t…, r…) neither replace nor stop them — queue=true waits after them — as during a takeover. 20.10
        /// e403: the overseer's unstuck o799218597 for Олеся, 36 s on, «replaced by order a799577779», her agent's goto to the
        /// ledge's edge. Why the order id may not break in now (a stop: of target, or of all), or null.
        /// </summary>
        string HeldBy(string id, string stopTarget)
        {
            if (string.IsNullOrEmpty(id) || "art".IndexOf(id[0]) < 0) return null;
            BotJob h = null;
            if (job != null && HoldsTillEnd(job.Id) && (stopTarget == null || stopTarget == job.Id)) h = job;
            if (h == null)
                foreach (BotJob q in queue)
                    if (HoldsTillEnd(q.Id) && (stopTarget == null || stopTarget == q.Id)) { h = q; break; }
            if (h == null) return null;
            return "not idle: " + (h.Id[0] == 'o' ? "the overseer's" : "the admin's") + " order " + h.Verb + " " + h.Id
                + (h == job ? " runs" : " waits") + " and holds me till its end — its end comes as an event; till then words and looks only";
        }

        static bool HoldsTillEnd(string id) => !string.IsNullOrEmpty(id) && (id[0] == 'o' || id[0] == 'p');

        /// <summary>Kinds of work taken up again after an order that broke in (each goes on from where the world is).</summary>
        /// A clay form too (16.11 «Проба»: Путята's agent stored, stewed and gave in the middle of five formings of his
        /// routine, 13:59–14:08, each «replaced by order a…», and five begun crocks and vessels stood by the store for good):
        /// the same begun form is finished after the order (at= and resume=true, Clay.cs).
        /// A smelt too (16.11 «Проба» e163: Василиса's agent cut her smelt with `casts` 14 s in and another with `charcoal`,
        /// the copper stayed in the crucible on the fire and the agent took it for lost): the crucible on the fire is the
        /// smelt's own resume, the molds it chose go with it, a pour made is only waited for (Smelting.cs SmeltSkill).
        static readonly string[] ResumableVerbs = { "helve", "smith", "build", "dig", "mow", "harvest", "form", "smelt" };

        /// <summary>The current work as a new job of the same order to take up after another, or null (not such a kind,
        /// not begun, or the new order is the same kind: then it is meant instead).</summary>
        BotJob Resumption(string newVerb, JObject o)
        {
            if (job == null || !job.Started || job.Orig == null || Array.IndexOf(ResumableVerbs, job.Verb) < 0) return null;
            // A form of another thing (or at another cell) is no «instead» of this one: this one is finished after it. The
            // same thing formed anew finds this begun one itself (Clay.cs BegunFormNear).
            if (job.Verb == newVerb && !(newVerb == "form" && job.Args["_formAt"] != null && !SameForm(job.Orig, o))) return null;
            if (job.Verb == "form" && job.Args["_formAt"] == null) return null;      // not at a form yet: nothing begun
            try
            {
                var a = (JObject)job.Orig.DeepClone();
                a["resumed"] = true;
                // What the helve's batch has left, not the whole of it again.
                if (job.Args["_resumeN"] != null) a["n"] = job.Args["_resumeN"];
                if (job.Verb == "form")
                {
                    a["at"] = job.Args["_formAt"].DeepClone();
                    a["resume"] = true;
                }
                if (job.Verb == "smelt")
                {
                    if (job.Args["_castsAt"] != null) a["_castsAt"] = job.Args["_castsAt"].DeepClone();
                    else if (job.Args["_smeltMolds"] != null)
                    {
                        a["molds"] = job.Args["_smeltMolds"].DeepClone();
                        a.Remove("mold");
                    }
                }
                return new BotJob { Id = job.Id, Verb = job.Verb, Args = a, Orig = job.Orig, Steps = Skill(job.Verb, a).GetEnumerator() };
            }
            catch (TaskFail)
            {
                return null;
            }
        }

        /// <summary>Two form orders for the same thing (what=, qty=, clay=, at= alike).</summary>
        static bool SameForm(JObject a, JObject b)
        {
            foreach (string k in new[] { "what", "qty", "clay", "at" })
            {
                string x = a[k] == null ? "" : a[k].ToString(Newtonsoft.Json.Formatting.None).ToLowerInvariant();
                string y = b[k] == null ? "" : b[k].ToString(Newtonsoft.Json.Formatting.None).ToLowerInvariant();
                if (x != y) return false;
            }
            return true;
        }

        /// <summary>The current job set aside: its finally blocks run, the body let go; the queue stays.</summary>
        void PauseCurrent(string why)
        {
            BotJob j = job;
            job = null;
            if (j == null) return;
            try { j.Steps.Dispose(); } catch { }
            CloseLeftLook();          // a lid it opened and the job dropped: its look as the store is now (StoreLooks.cs)
            ResetBody();
            WalkGuardsReset();          // a walk dropped half way keeps no guard up (Steps.cs; e94)
            Emit(TaskEv(j.Id, j.Verb, "paused", why));
        }

        /// <summary>
        /// A smith order of blooms (or with no what) while a helve batch runs: the batch takes one more bloom, the next one
        /// by hand on another anvil (the order's anvil=, else the nearest) as soon as the hammer strikes on its own; null
        /// when there is nothing to merge into.
        /// </summary>
        string MergeIntoRunning(string verb, JObject o, string id)
        {
            // A fish order while the line is already in the water: that fishing goes on, the line is not reeled in for a cast
            // anew (23.10 lab: two agents re-ordering fish every minute — «replaced by order» cut each cast). replace=true casts anew.
            if (verb == "fish" && job != null && job.Verb == "fish" && fishingHeld != null
                && !((bool?)o["queue"] ?? false) && !((bool?)o["replace"] ?? false))
                return "already fishing (order " + job.Id + "): " + (fishingNow ?? "casting") + "; the line stays in the water, the catch comes as that order's event (replace=true to cast anew)";
            if (verb != "smith" || job == null || job.Verb != "helve" || ((bool?)o["queue"] ?? false) || ((bool?)o["replace"] ?? false)) return null;
            string what = ((string)o["what"] ?? "").TrimStart('=');
            string input = ((string)job.Args["input"] ?? "ironbloom");
            if (what.Length > 0 && !input.StartsWith(what) && !what.StartsWith(input)) return null;
            int more = Math.Max(1, (int?)o["n"] ?? 1);
            job.Args["_extraN"] = ((int?)job.Args["_extraN"] ?? 0) + more;
            job.Args["_handNow"] = true;                                        // the hand on the side from now on (HelveBatch)
            if (o["anvil"] is JArray an) job.Args["hand"] = an.DeepClone();
            else if (o["hand"] != null) job.Args["hand"] = o["hand"].DeepClone();
            return "merged into the helve work " + job.Id + ": +" + more + " bloom(s) to it, hammered by hand on another anvil"
                + (o["anvil"] != null ? " (" + o["anvil"].ToString(Newtonsoft.Json.Formatting.None) + ")" : "") + " while the helve strikes its own";
        }

        void NeedBot()
        {
            if (bot == null || !bot.Alive) throw new TaskFail("the bot is not in the world (spawn it, or its chunk is not loaded)");
        }

        double Seconds => sapi.World.ElapsedMilliseconds / 1000.0;

        int lagMs;
        double lagUntil = -1;

        /// <summary>A test's overloaded server (debuglag): the server thread held a while each tick.</summary>
        void DebugLag()
        {
            if (lagMs > 0 && Seconds < lagUntil) System.Threading.Thread.Sleep(lagMs);
        }

        void TickJob(float dt)
        {
            if (bot == null || !bot.Alive) return;
            TickWatch.Part("chunks around");
            KeepChunksAround(bot.ServerPos.XYZ);
            TickWatch.Part("auto collect, hurt, wear");
            AutoCollect();
            HurtTick();                 // the blows held back, told (Wounds.cs)
            WearTick();                 // a tool worn out in the hand, told (Wear.cs)
            TickWatch.Part("works");
            try { WorksTick(); } catch (Exception e) { Log("works: " + e.Message); }      // the village's kilns and pits (Ready.cs)
            TickWatch.Part("air, edge, water");
            if (AirReflex()) return;    // up for air under water: the work waits (Movement.cs)
            EdgeGuard();                // no walking off a drop of more than four blocks (Movement.cs)
            TreadWater();
            TickWatch.Part("portal");
            PortalTick();               // off a translocator it just arrived by (Portal.cs)
            if (eatUntil > 0)
            {
                TickWatch.Part("eating");
                EatTick();
                return;                         // the work waits while the bot eats
            }
            TickWatch.Part("defence");
            if (DefendTick()) return;   // struck by a creature: it is fought, the work waits (Defense.cs)
            if (job == null)
            {
                if (queue.Count == 0)
                {
                    TickWatch.Part("idle");
                    IdleTick(dt);
                    return;
                }
                job = queue[0];
                queue.RemoveAt(0);
            }
            if (!job.Started)
            {
                job.Started = true;
                Emit(TaskEv(job.Id, job.Verb, "started", null));
            }
            if (Seconds < job.WaitUntil) return;
            TickWatch.Part("job");
            try
            {
                if (!job.Steps.MoveNext())
                {
                    FinishJob("done", job.Status);
                    return;
                }
                object y = job.Steps.Current;
                if (y is double) job.WaitUntil = Seconds + (double)y;
                else if (y is float) job.WaitUntil = Seconds + (float)y;
                else if (y is int) job.WaitUntil = Seconds + (int)y;
            }
            catch (TaskFail f)
            {
                FinishJob("failed", f.Message, f.Reason);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] job " + job.Verb + " crashed: " + e);
                FinishJob("failed", "error: " + e.Message);
            }
        }

        /// <summary>The job's end; reason: a failure's word given with it (a chain: its failing step's), else read from msg.</summary>
        void FinishJob(string state, string msg, string reason = null)
        {
            BotJob j = job;
            job = null;
            if (j == null) return;
            try { j.Steps.Dispose(); } catch { }     // runs the skill's finally blocks
            CloseLeftLook();
            ResetBody();
            WalkGuardsReset();          // and those its walks taken by hand never reach (Steps.cs; e94)
            if (state == "failed" && RestartAfterFight(j, msg)) return;      // its walk counted the fight as standing still (Defense.cs)
            if (state != "done")
            {
                string roastLeft = RoastLeftWords(j.Id);          // food it put in a fire stays there: said, not lost (e13)
                if (roastLeft != null) msg = string.IsNullOrEmpty(msg) ? roastLeft : msg + "; " + roastLeft;
            }
            JObject ev = TaskEv(j.Id, j.Verb, state, string.IsNullOrEmpty(msg) ? null : msg);
            if (state == "failed" && reason != null) ev["reason"] = reason;
            if (state == "failed" && msg != null) ev["msg"] = AfterFight(msg);         // a fight paused it just before (Defense.cs)
            AddRecovery(ev, j.Id);
            ForestEvent(ev, j.Id);
            BushEvent(ev, j.Id);
            Emit(ev);
            DealJobEnded(j.Id, state, msg);             // a paid work: hand-over, done, or a word to the player (Deals.cs)
        }

        void StopAll(string why)
        {
            if (job != null) FinishJob("stopped", why);
            BotJob[] dropped = queue.ToArray();
            queue.Clear();
            foreach (BotJob q in dropped)
            {
                Emit(TaskEv(q.Id, q.Verb, "stopped", why));
                DealJobEnded(q.Id, "stopped", why);
            }
            if (bot != null) ResetBody();
        }

        /// <summary>Progress note for Claude (not printed by the watcher unless --all) and the state file.</summary>
        void Progress(string msg)
        {
            if (job == null) return;
            job.Status = msg;
            Emit(TaskEv(job.Id, job.Verb, "progress", msg));
        }

        /// <summary>Order arguments to a point: x,y,z, "pos": [x,y,z], or "player": name of a player or a bot (its feet).</summary>
        Vec3d TargetOf(JObject o, bool eyes = false)
        {
            if (o["player"] != null)
            {
                Entity who = Someone((string)o["player"]);
                if (who == null) throw new TaskFail("no such player or bot in the world: " + o["player"]);
                return eyes ? who.ServerPos.XYZ.Add(0, who.LocalEyePos.Y, 0) : who.ServerPos.XYZ;
            }
            if (o["pos"] is JArray a && a.Count >= 3) return new Vec3d((double)a[0], (double)a[1], (double)a[2]);
            if (o["x"] != null && o["z"] != null)
            {
                double x = (double)o["x"], z = (double)o["z"];
                double y;
                if (o["y"] != null) y = (double)o["y"];
                else
                {
                    // Standing height on the ground of that column: below tree crowns, not on top of them.
                    int gy;
                    Classify((int)Math.Floor(x), (int)Math.Floor(z), out gy);
                    y = gy > 0 ? gy + 1 : sapi.World.BlockAccessor.GetRainMapHeightAt((int)x, (int)z) + 1;
                    // A fruit tree of an orchard over it: the ground under it, not its crown (27.10 Железный Брод: Будимир's
                    // go to 512121 513823 in the garden — «stuck…, 5 blocks above me: a ledge», the foliage at 121).
                    int fruit = UnderFruitTree((int)Math.Floor(x), (int)Math.Floor(z));
                    if (fruit != NoFeet) y = fruit;
                    // Of the places one stands in that column, the one nearest the bot's own height (e443).
                    int near = GroundNear((int)Math.Floor(x), (int)Math.Floor(z), bot != null ? bot.ServerPos.Y : y);
                    y = near != NoFeet ? near : UnderRoof(x, z, y);
                }
                return new Vec3d(x, y, z);
            }
            // With a usable example of the bot's own place (16.11 «Проба» e160: Ульяна's pathcheck ×2, look ×2, inspect ×2
            // without a point, «where? give x,z…» each time and the same order again).
            string here = bot == null ? "" : "; e.g. x=" + (int)Math.Floor(bot.ServerPos.X) + " z=" + (int)Math.Floor(bot.ServerPos.Z)
                + " or pos=[" + (int)Math.Floor(bot.ServerPos.X) + "," + (int)Math.Floor(bot.ServerPos.Y) + "," + (int)Math.Floor(bot.ServerPos.Z)
                + "] is where I stand now — give the point you mean";
            throw new TaskFail("where? give x,z (y optional), pos=[x,y,z] or player=name" + here);
        }

        /// <summary>
        /// Under a roof near the bot (a barn, a pen under thatch, a house) the place at x,z is the floor at the bot's own
        /// level, not the top of the column: 21.10 23:00 Аве's goto x=511793 z=511760 to the pigs went for 511793 119 511760
        /// on the barn's roof, «no path» three times (e435). Rock or soil overhead is the land (a cave under a hill): the top.
        /// </summary>
        /// <summary>
        /// x z with no y (e443, 22.10 11:00 Клод: goto to the mill's roof at 132 over the ground at 114, a ride's goal at y 1):
        /// the feet cell of that column nearest refY (the bot's own height) among the places one stands — out of water, not
        /// on a crown or a trunk (Routes.cs RouteStand); one with rock or soil overhead (a cave) counts 8 farther. NoFeet when
        /// its land is not loaded or nowhere in it one stands (deep water: its top, where one swims, if nothing else).
        /// </summary>
        const int CaveBelow = 6;            // a place under the land this far below the feet is no goal of a walk (descend)

        int GroundNear(int x, int z, double refY)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (ba.GetChunkAtBlockPos(new BlockPos(x, (int)Math.Max(1, Math.Min(250, refY)), z, 0)) == null) return NoFeet;
            int top = Math.Min(ba.MapSizeY - 2, Math.Max(ba.GetRainMapHeightAt(x, z), (int)refY) + 2);
            int best = NoFeet, wet = NoFeet;
            double bestScore = double.MaxValue;
            bool landAbove = false;
            var p = new BlockPos(x, top, z, 0);
            for (int yy = top; yy >= 2; yy--)
            {
                p.Y = yy;
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                // Never a cave far under the feet: no place on the land of that column (a low crown, a bush on the ground)
                // made its floor the goal (23.10 «Рудный Ключ» Забава: a scout's hop to 512311 513977, leaves on the soil
                // at 116, the only place to stand a cave at 62 — the way over the land went down to it, no way back up). Going
                // under the land is `descend`; with no place here TargetOf takes the land under the crown.
                if (landAbove && yy < refY - CaveBelow) continue;
                if (RouteStand(p))
                {
                    // under the land a place counts 8 farther: a cave below the bot's ground loses to that ground, a floor
                    // under a sod roof still wins over the roof's top
                    double score = Math.Abs(yy - refY) + (landAbove ? 8 : 0);
                    if (score < bestScore) { bestScore = score; best = yy; }
                }
                else if (wet == NoFeet && !landAbove && RouteWater(p)) wet = yy;
                if (b != null && b.Id != 0)
                {
                    EnumBlockMaterial m = b.BlockMaterial;
                    if (m == EnumBlockMaterial.Stone || m == EnumBlockMaterial.Soil || m == EnumBlockMaterial.Gravel || m == EnumBlockMaterial.Sand
                        || m == EnumBlockMaterial.Ore) landAbove = true;
                }
            }
            return best != NoFeet ? best : wet;
        }

        /// <summary>The feet's height on the ground under a fruit tree topping the column x z (its stem, branches and foliage
        /// are no ground; its crown no place to stand, RouteStand); NoFeet when no fruit tree is there.</summary>
        int UnderFruitTree(int x, int z)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int top = ba.GetRainMapHeightAt(x, z);
            var p = new BlockPos(x, top + 1, z, 0);
            bool fruit = false;
            for (int yy = top + 1; yy > Math.Max(1, top - 24); yy--)
            {
                p.Y = yy;
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                if (b == null || b.Id == 0) continue;
                if ((b.Code?.Path ?? "").StartsWith("fruittree-")) { fruit = true; continue; }
                if (b.BlockMaterial == EnumBlockMaterial.Leaves || b.BlockMaterial == EnumBlockMaterial.Plant) continue;
                return fruit ? yy + 1 : NoFeet;
            }
            return NoFeet;
        }

        double UnderRoof(double x, double z, double top)
        {
            if (bot == null || HorizDist(bot.ServerPos.XYZ, new Vec3d(x, top, z)) > 48) return top;
            int cx = (int)Math.Floor(x), cz = (int)Math.Floor(z);
            int feet = ColumnFeet(cx, cz, (int)Math.Floor(bot.ServerPos.Y + 0.01));
            if (feet == NoFeet || feet > top - 2 || top - feet > 8) return top;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int yy = feet + 2; yy < top; yy++)
            {
                Block b = ba.GetBlock(new BlockPos(cx, yy, cz, 0));
                if (b == null || b.Id == 0 || b.Replaceable >= 6000) continue;
                EnumBlockMaterial m = b.BlockMaterial;
                if (m == EnumBlockMaterial.Stone || m == EnumBlockMaterial.Soil || m == EnumBlockMaterial.Gravel || m == EnumBlockMaterial.Sand
                    || m == EnumBlockMaterial.Ore || m == EnumBlockMaterial.Ice || m == EnumBlockMaterial.Snow) return top;
                return feet;                    // wood, thatch, boards, tiles: a roof
            }
            return top;
        }

        IPlayer PlayerByName(string name)
        {
            if (string.IsNullOrEmpty(name)) return null;
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
            {
                if (InGame(p) && p.PlayerName.Equals(name, StringComparison.OrdinalIgnoreCase)) return p;
            }
            return null;
        }
    }
}
