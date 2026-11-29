using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        /// <summary>How long a cook waits for a fire another roasts at (a roast of a few pieces takes 2–4 minutes).</summary>
        const double FireQueueWait = 240;
        /// <summary>A cook waiting this long at a taken fire builds one of its own beside it (25.10 «Железный Брод»: one fire
        /// for the village, Лада, Ратмир and Будимир «the fire is taken» at once, with tens of firewood in their bags).</summary>
        const double OwnFireAfter = 30;
        const double OwnFireOff = 5.5;      // m from the taken fire: beside it, past the 3 m in which campfire build reuses a fire

        /// <summary>
        /// A fire of the bot's own built and lit beside a taken one (on the bot's side of it, OwnFireOff off), of the bot's
        /// firewood or the chests' near (firepitConstructable: 4 firewood): built[0] — where; why[0] — why not.
        /// lit=false: only built, its fuel left to the work (a smelt puts in charcoal: firewood burns at 700 °C).
        /// </summary>
        IEnumerable<object> OwnFireBeside(Vec3d taken, JObject order, BlockPos[] built, string[] why, bool lit = true)
        {
            Vec3d me = bot.ServerPos.XYZ;
            double ox = me.X - taken.X, oz = me.Z - taken.Z, olen = Math.Sqrt(ox * ox + oz * oz);
            if (olen < 0.5) { ox = 1; oz = 0; olen = 1; }
            var own = new JObject { ["build"] = true, ["light"] = true, ["x"] = taken.X + ox / olen * OwnFireOff, ["y"] = taken.Y,
                ["z"] = taken.Z + oz / olen * OwnFireOff };
            if (order != null && order["for"] != null) own["for"] = order["for"].DeepClone();
            var at = new BlockPos[1];
            using (IEnumerator<object> it = UseFirepit(own, at).GetEnumerator())
                while (true)
                {
                    try { if (!it.MoveNext()) break; }
                    catch (TaskFail f) { why[0] = f.Message; yield break; }
                    yield return it.Current;
                }
            if (at[0] == null || at[0].Equals(taken.AsBlockPos)) { why[0] = "no place for a fire beside it"; yield break; }
            if (!lit)
            {
                built[0] = at[0];
                Progress("a firepit of my own at " + P(at[0]) + ", beside the one at " + P(taken.AsBlockPos));
                yield break;
            }
            var be = sapi.World.BlockAccessor.GetBlockEntity(at[0]) as BlockEntityFirepit;
            for (int k = 0; be != null && k < 4 && be.Inventory[0].StackSize < FireFull; k++)
                if (!Feed(be, FireFull)) break;
            using (IEnumerator<object> it = LightFirepit(at[0]).GetEnumerator())
                while (true)
                {
                    try { if (!it.MoveNext()) break; }
                    catch (TaskFail f) { why[0] = f.Message; yield break; }
                    yield return it.Current;
                }
            built[0] = at[0];
            Progress("a fire of my own at " + P(at[0]) + ", beside the taken one at " + P(taken.AsBlockPos));
        }
        static readonly Dictionary<string, WorkplaceMemory> workplaceLedgers = new Dictionary<string, WorkplaceMemory>();
        WorkplaceMemory Workplaces()
        {
            string path = Path.Combine(GamePaths.DataPath, "claudebots", "workplaces-state.json");
            WorkplaceMemory value;
            if (!workplaceLedgers.TryGetValue(path, out value)) workplaceLedgers[path] = value = new WorkplaceMemory(path);
            return value;
        }
        static bool WorkplaceMatch(string code, string pattern)
        {
            code = (code ?? "").ToLowerInvariant();
            int colon = code.IndexOf(':'); if (colon >= 0) code = code.Substring(colon + 1);
            foreach (string raw in (pattern ?? "").ToLowerInvariant().Split('|'))
            {
                string p = raw.Trim();
                if (p.Length == 0) continue;
                if (code == p || code.StartsWith(p + "-", StringComparison.Ordinal) || (p.StartsWith("*", StringComparison.Ordinal) && p.Length > 1 && code.Contains(p.Substring(1)))) return true;
            }
            return false;
        }
        Entity WorkplaceEntity(long id)
        {
            // Loaded entities only: a last position is not proof the animal is there.
            return sapi.World.GetEntityById(id);
        }
        string WorkplaceInvalid(JObject need, JObject target, JObject order)
        {
            string kind = (string)need["kind"] ?? "block";
            if (kind == "entity")
            {
                Entity e = WorkplaceEntity((long?)target["entity"] ?? 0);
                if (e == null || !e.Alive || e == bot || !WorkplaceMatch(e.Code?.ToShortString(), (string)need["match"])) return "entity missing or changed";
                if (e.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 256) return "entity outside search area";
                target["pos"] = new JArray(e.ServerPos.X, e.ServerPos.Y, e.ServerPos.Z);
                return WorkBlocked(e.ServerPos.AsBlockPos, ForPlayer(order));
            }
            Vec3d at = JourneyPoint(target["pos"]);
            var pos = new BlockPos((int)Math.Floor(at.X), (int)Math.Floor(at.Y), (int)Math.Floor(at.Z), 0);
            if (sapi.World.BlockAccessor.GetChunkAtBlockPos(pos) == null) return "not_loaded";
            if (kind == "point") return WorkBlocked(pos, ForPlayer(order));
            var block = sapi.World.BlockAccessor.GetBlock(pos);
            if (block.Id == 0 || !WorkplaceMatch(block.Code?.ToShortString(), (string)need["match"])) return "block missing or changed";
            target["block"] = block.Code.ToShortString();
            return UseCheck(pos, order, "workplace");
        }
        /// <summary>What block of a remembered workplace is gone (the anvil taken away, the forge broken), or null. An
        /// unloaded place or an animal out of sight proves nothing.</summary>
        /// <summary>
        /// Whether the piece of an unfinished forging is still on its anvil: true (piece: what lies there), false when the
        /// anvil is loaded and holds no work, null when it is not known (no anvil in the record, its land not loaded).
        /// </summary>
        bool? SmithPieceLeft(JObject goal, out string piece)
        {
            piece = null;
            var target = goal?["targets"]?["anvil"] as JObject;
            if (!(target?["pos"] is JArray)) return null;
            Vec3d at = JourneyPoint(target["pos"]);
            var pos = new BlockPos((int)Math.Floor(at.X), (int)Math.Floor(at.Y), (int)Math.Floor(at.Z), 0);
            if (sapi.World.BlockAccessor.GetChunkAtBlockPos(pos) == null) return null;
            var anvil = sapi.World.BlockAccessor.GetBlockEntity(pos) as BlockEntityAnvil;
            if (anvil == null) return null;                 // (no anvil there: WorkplaceGone releases it)
            if (anvil.WorkItemStack == null) return false;
            piece = anvil.WorkItemStack.Collectible.Code.Path + " on the anvil at " + P(pos);
            return true;
        }

        string WorkplaceGone(JObject goal)
        {
            var needs = goal?["definition"]?["needs"] as JArray;
            var targets = goal?["targets"] as JObject;
            if (needs == null || targets == null) return null;
            foreach (JToken t in needs)
            {
                var need = t as JObject;
                if (need == null || ((string)need["kind"] ?? "block") != "block") continue;
                var target = targets[(string)need["key"] ?? ""] as JObject;
                if (!(target?["pos"] is JArray)) continue;
                Vec3d at = JourneyPoint(target["pos"]);
                var pos = new BlockPos((int)Math.Floor(at.X), (int)Math.Floor(at.Y), (int)Math.Floor(at.Z), 0);
                if (sapi.World.BlockAccessor.GetChunkAtBlockPos(pos) == null) continue;
                Block block = sapi.World.BlockAccessor.GetBlock(pos);
                if (block.Id == 0 || !WorkplaceMatch(block.Code?.ToShortString(), (string)need["match"]))
                    return ((string)target["block"] ?? (string)need["match"] ?? "the block") + " at " + pos.X + " " + pos.Y + " " + pos.Z
                        + " is gone (now " + (block.Code?.ToShortString() ?? "air") + ")";
            }
            return null;
        }
        /// <summary>Whether every station of an unfinished work lies farther than `far` from `here` (a journey, another place).</summary>
        bool WorkplaceFar(JObject goal, Vec3d here, double far)
        {
            var targets = goal?["targets"] as JObject;
            if (targets == null || here == null) return false;
            int seen = 0;
            foreach (var kv in targets)
            {
                var target = kv.Value as JObject;
                if (!(target?["pos"] is JArray)) continue;
                seen++;
                if (JourneyPoint(target["pos"]).DistanceTo(here) <= far) return false;
            }
            return seen > 0;
        }
        /// <summary>
        /// Another bot's interrupted roast holds a fire with nothing in it: nothing of that roast is left there, so the fire
        /// is free (18.10 e214: a roast that put no root in kept the village fire «occupied by 11:roast» while Чеслава starved).
        /// A roast running now keeps its lease and is not touched.
        /// </summary>
        void StaleRoastClaim(WorkplaceMemory ledger, string resource, string owner, JObject target)
        {
            string other = ledger.Blocked(resource, owner, Now());
            if (other == null || !other.EndsWith(":roast", StringComparison.Ordinal) || !(target?["pos"] is JArray)) return;
            int bot;
            if (!int.TryParse(other.Substring(0, other.IndexOf(':')), out bot)) return;
            string phase = (string)ledger.Goal(bot, "roast")?["phase"];
            if (phase != "interrupted" && phase != "working") return;
            Vec3d at = JourneyPoint(target["pos"]);
            var be = sapi.World.BlockAccessor.GetBlockEntity(new BlockPos((int)Math.Floor(at.X), (int)Math.Floor(at.Y), (int)Math.Floor(at.Z), 0)) as BlockEntityFirepit;
            if (be == null) return;
            // The cook gone from its fire (out of the world, or walked off to other work): what is in it is the next cook's
            // to look after (18.10 17:17, e212: Чеслава at 13% «occupied by 13:roast» while Вышата mowed 53 m off).
            ClaudeBotSystem cook = null;
            foreach (ClaudeBotSystem b in mgr.Bots) if (b.Def.Id == bot) { cook = b; break; }
            bool away = cook == null || !cook.InWorld || cook.bot.ServerPos.XYZ.DistanceTo(at) > 10;
            bool empty = be.Inventory[1].Empty && be.Inventory[2].Empty;
            // A roast «working» for minutes at a fire still cold with nothing in it does nothing there: its cook roasts at
            // another fire (26.10 «Железный Брод» 09:38: Лада's roast was given the cold firepit 512127 116 513832, went to
            // the burning one beside it, and her claim on the cold one turned Забава's smelt there away — «occupied by
            // 5:roast» — onto the burning one, where firewood was too cool for copper).
            bool idle = empty && !be.IsBurning && Now() - ((double?)ledger.Goal(bot, "roast")?["updated"] ?? Now()) > 120;
            if (phase == "working" && !away && !idle) return;   // at the fire, at its roast
            // Done roasting, the food only waiting in the output: nothing to look after — the next cook takes it out and
            // roasts (18.10 13:17, e231: Богумила's 10 roasted meat held the burning village fire «occupied by 11:roast»
            // while she rested; Вышата at 23% and Твердислав could not roast).
            bool done = be.Inventory[1].Empty && !be.Inventory[2].Empty;
            // A cold fire with the roots still in it is work nobody does now: the next cook takes it over and finishes them
            // (RoastSkill), as a player would (18.10 e212: Вышата «occupied by 11:roast» at a fire gone out an hour before).
            if (!empty && !done && be.IsBurning && !away) return;
            ledger.Phase(bot, "roast", "released", Now());
            RecoveryNote("release", "roast: " + other + (empty ? " left nothing in the fire" : done ? " left only its roasted food in the fire"
                : away ? " went away from the fire" : " left the fire cold") + "; its claim is released", "busy");
        }
        const int AtHand = 6;               // a workplace this near the bot is taken before the remembered and the census'

        /// <summary>Firepits to cook on in order: the one the order names, then burning ones, then the rest as they were; a
        /// half-built one (construct1–4) is no fire to cook on and goes.</summary>
        void OrderFires(List<JObject> list)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var rank = new Dictionary<JObject, int>();
            for (int i = 0; i < list.Count; i++)
            {
                JObject t = list[i];
                int r = 2;
                var a = t["pos"] as JArray;
                if ((string)t["source"] == "order") r = 0;
                else if (a != null && a.Count >= 3)
                {
                    var p = new BlockPos((int)Math.Floor((double)a[0]), (int)Math.Floor((double)a[1]), (int)Math.Floor((double)a[2]), 0);
                    Block b = ba.GetBlock(p);
                    if (b?.Code != null && b.Code.Path.Contains("construct")) r = 9;
                    else if ((ba.GetBlockEntity(p) as BlockEntityFirepit)?.IsBurning == true) r = 1;
                }
                rank[t] = r * 1000 + i;
            }
            list.RemoveAll(t => rank[t] >= 9000);
            list.Sort((x, y) => rank[x].CompareTo(rank[y]));
        }

        IEnumerable<JObject> WorkplaceCandidates(JObject need, JObject remembered, bool pending, int radius)
        {
            var result = new List<JObject>(); var seen = new HashSet<string>();
            Action<JObject> add = t => {
                if (t == null || result.Count >= 24) return;
                string resource = WorkplaceMemory.Resource(t);
                if (resource != null && seen.Add(resource)) result.Add((JObject)t.DeepClone());
            };
            if (pending) { if (remembered != null) yield return (JObject)remembered.DeepClone(); yield break; }
            string kind = (string)need["kind"] ?? "block";
            if (kind == "point") {
                if (need["pos"] != null) yield return new JObject { ["pos"] = need["pos"].DeepClone() };
                yield break;
            }
            // Explicit instructions take precedence; memory precedes shared hints.
            var hints = need["candidates"] as JArray ?? new JArray();
            foreach (var h in hints) if ((string)h["source"] == "order") add(h as JObject);
            // One at hand next (a few steps), as a player uses the fire he stands by (23.10 «Рудный Ключ»: Всеволод lit a
            // fire by the lake, and his roast walked 63 m to the village's census fires instead).
            if (kind == "block" && result.Count == 0)
                foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, AtHand, 3, b => b.Id != 0 && WorkplaceMatch(b.Code?.ToShortString(), (string)need["match"]), 4))
                    if (UseSpots(p, AimPointsOf(p)).Count > 0) add(new JObject { ["pos"] = new JArray(p.X, p.Y, p.Z), ["source"] = "local" });
            bool fires = kind == "block" && ((string)need["match"] ?? "").Contains("firepit");
            // A fire burning within reach is the one to cook on (23.10 «Рудный Ключ»: the census' cold and half-built firepits
            // were tried before the one that burned 17 m off).
            if (fires)
                foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 24, 6, b => b is BlockFirepit, 8))
                    if ((sapi.World.BlockAccessor.GetBlockEntity(p) as BlockEntityFirepit)?.IsBurning == true && UseSpots(p, AimPointsOf(p)).Count > 0)
                        add(new JObject { ["pos"] = new JArray(p.X, p.Y, p.Z), ["source"] = "local" });
            foreach (var h in hints) if ((string)h["source"] == "purpose") add(h as JObject);
            add(remembered);
            foreach (var h in hints) add(h as JObject);
            if (fires) OrderFires(result);
            foreach (JObject target in result) yield return target;
            result.Clear();
            // Scan only if all known targets failed. A remembered usable workstation
            // costs no neighbourhood scan on the next order.
            var centers = new List<Vec3d>(); centers.Add(bot.ServerPos.XYZ);
            JToken anchor = remembered?["pos"];
            if (anchor == null) foreach (var h in hints) if (h["pos"] is JArray) { anchor = h["pos"]; break; }
            if (anchor != null) {
                Vec3d known = JourneyPoint(anchor);
                if (known.DistanceTo(bot.ServerPos.XYZ) <= 256 && known.DistanceTo(bot.ServerPos.XYZ) > radius) centers.Add(known);
            }
            foreach (Vec3d center in centers)
            {
                if (kind == "entity")
                {
                    var animals = new List<Entity>(sapi.World.GetEntitiesAround(center, radius, 8,
                        e => e != bot && e.Alive && WorkplaceMatch(e.Code?.ToShortString(), (string)need["match"])));
                    animals.Sort((a,b) => a.ServerPos.XYZ.SquareDistanceTo(center).CompareTo(b.ServerPos.XYZ.SquareDistanceTo(center)));
                    foreach (Entity e in animals) add(new JObject { ["entity"] = e.EntityId, ["pos"] = new JArray(e.ServerPos.X,e.ServerPos.Y,e.ServerPos.Z), ["source"] = "local" });
                }
                else
                    foreach (BlockPos p in FindBlocks(center, radius, 8, b => b.Id != 0 && WorkplaceMatch(b.Code?.ToShortString(), (string)need["match"]), 24))
                    {
                        // No discovery of fully enclosed ore or equipment through solid blocks.
                        if (UseSpots(p, AimPointsOf(p)).Count == 0) continue;
                        add(new JObject { ["pos"] = new JArray(p.X,p.Y,p.Z), ["source"] = "local" });
                    }
            }
            foreach (JObject target in result) yield return target;
        }
        IEnumerable<object> WorkplaceApproach(JObject need, JObject target)
        {
            Vec3d at = JourneyPoint(target["pos"]);
            string kind = (string)need["kind"] ?? "block";
            if (kind == "block")
            {
                var p = new BlockPos((int)Math.Floor(at.X), (int)Math.Floor(at.Y), (int)Math.Floor(at.Z), 0);
                foreach (object step in ReachToUse(p)) yield return step;
            }
            else if (kind == "entity")
            {
                Entity e = WorkplaceEntity((long)target["entity"]);
                if (e == null) throw new TaskFail("target animal disappeared", "blocked");
                foreach (object step in ReachMilkAnimal(e)) yield return step;
            }
            else foreach (object step in GotoSkill(at, 1.2)) yield return step;
        }
        /// <summary>A smith order that goes on with the forging left unfinished: the same recipe, or one of them names none
        /// (the half-shaped piece carries its own recipe, and smith refuses a piece of another).</summary>
        static bool SameForging(string verb, string previous, JObject order)
        {
            if (verb != "smith" || string.IsNullOrEmpty(previous)) return false;
            JObject prev;
            try { prev = JObject.Parse(previous); } catch (Newtonsoft.Json.JsonException) { return false; }
            if ((string)prev["do"] != "smith") return false;
            string pr = (string)prev["recipe"], nr = (string)order["recipe"];
            return pr == null || nr == null || pr == nr;
        }

        /// <summary>
        /// The skill went to another block than the one the workplace step held (a roast to the fire that caught, a smelt
        /// off a fire burning firewood): the claim goes with it — off the one left, onto the one used if nobody holds it
        /// (held by another: the skill shares it as it does, the claim is only let go). 26.10 «Железный Брод» 09:38: Лада's
        /// roast held the cold firepit 512127 116 513832 while roasting at the burning one beside it, and Забава's smelt on
        /// the cold one, named firepit=, was «occupied by 5:roast».
        /// </summary>
        void FollowMovedWork(WorkplaceMemory ledger, JArray needs, JObject targets, List<string> resources, JObject resolved,
            string name, JObject definition, string signature, bool retain)
        {
            string owner = WorkplaceMemory.Owner(def.Id, name);
            foreach (JToken t in needs)
            {
                var need = t as JObject;
                if (need == null || ((string)need["kind"] ?? "block") != "block") continue;
                string field = (string)need["key"];
                var now = resolved[field] as JArray;
                var target = targets[field] as JObject;
                if (now == null || now.Count < 3 || target == null || !(target["pos"] is JArray)) continue;
                var moved = new JObject { ["pos"] = now.DeepClone(), ["source"] = "moved" };
                string was = WorkplaceMemory.Resource(target), at = WorkplaceMemory.Resource(moved);
                if (at == null || at == was) continue;
                var pos = new BlockPos((int)Math.Floor((double)now[0]), (int)Math.Floor((double)now[1]), (int)Math.Floor((double)now[2]), 0);
                Block block = sapi.World.BlockAccessor.GetBlock(pos);
                if (block?.Code != null) moved["block"] = block.Code.ToShortString();
                resources.Remove(was);
                ledger.Release(owner);
                if (((bool?)need["exclusive"] ?? true) && !resources.Contains(at) && ledger.Blocked(at, owner, Now()) == null) resources.Add(at);
                targets[field] = moved;
                ledger.Record(def.Id, name, definition, targets, resources, signature, retain ? "working" : "ready", Now());
            }
        }

        static bool SameProduction(string verb,string previous,JObject order)
        {
            if(verb!="produce" || string.IsNullOrEmpty(previous) || order["processId"]==null) return false;
            try
            {
                var old=JObject.Parse(previous);
                return (string)old["do"]==verb && (string)old["processId"]==(string)order["processId"]
                    && (string)old["recipe"]==(string)order["recipe"];
            }
            catch(Newtonsoft.Json.JsonException) { return false; }
        }

        static string WorkplaceSignature(string verb, JObject order, JArray needs)
        {
            var skip = new HashSet<string> { "id", "do", "workplace", "workplaceSpec", "ifidle", "queue", "n", "pos", "x", "y", "z" };
            foreach (var need in needs) skip.Add((string)need["key"]);
            // The same forging goes on whether it is named by its ingot or by the half-shaped piece (15.10 Михаил: «smith
            // what=ingot-iron recipe=anvilpart-top-iron», stopped, then «what=workitem-iron» with the same recipe — «unfinished
            // work at smith» for three minutes until he found «workplace release»).
            if (verb == "smith" && order["recipe"] != null) skip.Add("what");
            if (verb == "produce") { skip.Add("buildSite"); skip.Add("resume"); }
            var keys = new List<string>(); foreach (var p in order.Properties()) if (!skip.Contains(p.Name)) keys.Add(p.Name);
            keys.Sort(StringComparer.Ordinal);
            var signature = new JObject { ["do"] = verb };
            foreach (string k in keys) signature[k] = order[k].DeepClone();
            return signature.ToString(Newtonsoft.Json.Formatting.None);
        }
        // A skill that leaves nothing of its own at the station until a certain moment clears this flag at that moment.
        // 18.10 e209: Твердислав's roast failed for firewood before he put a root into the village fire, yet the fire
        // stayed «interrupted» under him and nobody else could roast while the village starved. A smelt likewise until
        // its crucible is on the fire (19.10 e374: «нужно 60 самородков, есть 20» left the record behind).
        bool workplaceUntouched;
        IEnumerable<object> WorkplaceSkill(string verb, JObject order)
        {
            WorkplaceMemory ledger = Workplaces();
            if (verb == "workplace" && ((string)order["action"] == "release" || (string)order["action"] == "forget"))
            {
                string goal = ((string)order["name"] ?? "").Trim().ToLowerInvariant();
                if ((string)order["action"] == "forget") ledger.Forget(def.Id, goal);
                else ledger.Phase(def.Id, goal, "released", Now());
                ledger.Release(WorkplaceMemory.Owner(def.Id, goal));
                job.Status = "workplace " + goal + ": " + (string)order["action"]; yield break;
            }
            var spec = order["workplaceSpec"] as JObject;
            var needs = spec?["needs"] as JArray;
            string name = (string)spec?["name"];
            if (string.IsNullOrWhiteSpace(name) || name.Length > 64 || needs == null || needs.Count < 1 || needs.Count > 6)
                throw new TaskFail("invalid workplace description", "blocked");
            if ((bool?)spec["observeOnly"] ?? false)
            {
                // Coordinates of arbitrary existing processes are observations, not a
                // new approach rule. In particular, remote mining/building keeps its
                // own loading, range, path and interruption logic unchanged.
                var seen = new JObject();
                foreach (JObject need in needs) {
                    JourneyPoint(need["pos"]);
                    seen[(string)need["key"]] = new JObject { ["pos"] = need["pos"].DeepClone() };
                }
                foreach (object step in SkillCore(verb, order)) yield return step;
                // An incidental coordinate must not erase unfinished named work
                // which happens to have the same name as this verb.
                if (!WorkplaceMemory.Pending(ledger.Goal(def.Id,name)))
                    ledger.Record(def.Id,name,(JObject)spec["definition"],seen,new List<string>(),"","observed",Now());
                yield break;
            }
            int radius = Math.Max(4, Math.Min(32, (int?)spec["radius"] ?? 24));
            bool passive = verb == "workplace" || verb == "goto";
            JObject previous = ledger.Goal(def.Id, name);
            bool pending = WorkplaceMemory.Pending(previous);
            string signature = WorkplaceSignature(verb, order, needs), owner = WorkplaceMemory.Owner(def.Id, name);
            string gone = pending ? WorkplaceGone(previous) : null;
            if (gone != null)
            {
                // 14.10 Михаил: the player moved the anvil from the mill into the workshop, the half-forged head went with
                // the old one, and «unfinished work at smith» held every forging on the new anvil until he was told to
                // release it. Work whose station is gone is gone with it.
                ledger.Phase(def.Id, name, "released", Now());
                ledger.Release(owner);
                RecoveryNote("release", name + ": " + gone + "; its unfinished work is released", "blocked");
                Progress("workplace " + name + ": " + gone + ", released the unfinished work there");
                previous = ledger.Goal(def.Id, name);
                pending = false;
            }
            // Work left unfinished at a station far from here (a journey, another village) does not hold the same work here:
            // what lies there stays there for whoever comes back, the record is let go (20.10 16:33 Богумила: a bushmeat roast
            // left at a firepit in village 1, 7 km off, made every roast at home «target more than 256 m away; unfinished work
            // stays at its original target» — she could not fry Ратибор's fish at either fire of her own village).
            if (pending && WorkplaceFar(previous, bot.ServerPos.XYZ, 256))
            {
                ledger.Phase(def.Id, name, "released", Now());
                ledger.Release(owner);
                RecoveryNote("release", name + ": its unfinished work is far from here; released", "blocked");
                Progress("workplace " + name + ": the unfinished work there is far away, released it");
                previous = ledger.Goal(def.Id, name);
                pending = false;
            }
            // Other forging while an old piece lies on no anvil (taken off, put away, the anvil empty): nothing of that work is
            // left to resume, the record is let go (18.10 e264: Михаил's «shovelhead-tinbronze» record held every new forging
            // «unfinished work at smith» from 16:19 till evening, the anvil 511805 116 511728 empty, the piece in the store).
            string piece = null;
            // Nor any smelt: SmeltSkill takes up what an earlier one left on its fire (the crucible loaded, or the metal set
            // in it) whatever molds the new order names (19.10 e374: Вышата's smelt for other molds «unfinished work at
            // smelt» after every restart, the agent going round smelt and release).
            bool otherWork = pending && !passive && (string)previous["signature"] != signature && !SameForging(verb, (string)previous["signature"], order)
                && !SameProduction(verb,(string)previous["signature"],order) && verb != "roast" && verb != "smelt";
            if (otherWork && verb == "smith" && SmithPieceLeft(previous, out piece) == false)
            {
                ledger.Phase(def.Id, name, "released", Now());
                ledger.Release(owner);
                RecoveryNote("release", name + ": no piece of the old work on its anvil; its unfinished work is released", "blocked");
                Progress("workplace " + name + ": the old work's anvil is empty, released it");
                previous = ledger.Goal(def.Id, name);
                pending = otherWork = false;
            }
            // Any roast goes on with the roast left unfinished: RoastSkill finishes what is in the fire first (18.10 e212
            // Богумила's tuleroot stayed in the fire, and every roast of cattailroot after it was «unfinished work at roast»).
            if (otherWork)
                throw new TaskFail("unfinished work at " + name + (piece != null ? " (" + piece + ")" : "") + "; finish it, or let it go: "
                    + "workplace action=release name=" + name + " (bot.py работа-снять " + name + ")", "busy");
            var targets = new JObject(); var resources = new List<string>();
            var resolved = (JObject)order.DeepClone(); resolved.Remove("workplaceSpec");
            if (verb == "roast") resolved["takeOver"] = pending;     // what is in that fire is this bot's own unfinished roast
            double deadline = Seconds + 120;
            bool began = false, done = false;
            try
            {
                foreach (JObject need in needs)
                {
                    string field = (string)need["key"], kind = (string)need["kind"] ?? "block";
                    if (string.IsNullOrWhiteSpace(field) || field == "do" || field == "id" || field == "steps" || field == "workplaceSpec"
                        || targets[field] != null || (kind != "point" && kind != "block" && kind != "entity"))
                        throw new TaskFail("invalid workplace target field/kind", "blocked");
                    var old = previous?["targets"]?[field] as JObject;
                    string why = "nothing found", reason = "blocked", occupied = null;
                    int walked = 0;
                    // A fire another cook roasts at is waited for in turn, as a player stands by it (19.10 e330 Чеслава:
                    // «occupied by 13:roast; no usable alternative found» three times in 45 s while Вышата roasted there,
                    // a roast takes 2–4 minutes; the agent only tried again).
                    double queueUntil = verb == "roast" || verb == "meal" ? Seconds + FireQueueWait : 0, queueSaid = 0, queueStart = Seconds;
                    Vec3d occupiedAt = null;
                    bool ownFireTried = false;
                candidates:
                    foreach (JObject target in WorkplaceCandidates(need, old, pending, radius))
                    {
                        if (Seconds >= deadline || walked >= 6) break;
                        // A far one does not hide why the near ones would not do (18.10 13:48, e237: Чеслава's firepit 0.7 m
                        // off was «occupied by 13:roast», the answer said «target more than 256 m away» of an old one)
                        if (target["pos"] != null && JourneyPoint(target["pos"]).DistanceTo(bot.ServerPos.XYZ) > 256) { if (why == "nothing found") why = "target more than 256 m away"; continue; }
                        why = WorkplaceInvalid(need, target, order);
                        if (why == "not_loaded") {
                            Vec3d at = JourneyPoint(target["pos"]);
                            LoadArea((int)at.X-2,(int)at.Z-2,(int)at.X+2,(int)at.Z+2);
                            yield return 2.0;
                            why = WorkplaceInvalid(need, target, order);
                        }
                        if (why != null) { RecoveryNote("exclude", name + "/" + field + ": " + why, "blocked"); continue; }
                        string resource = WorkplaceMemory.Resource(target);
                        bool exclusive = (bool?)need["exclusive"] ?? kind != "point";
                        if (exclusive && resources.Contains(resource)) { why = "same object cannot fill two workplace slots"; continue; }
                        if (exclusive) StaleRoastClaim(ledger, resource, owner, target);
                        if (exclusive && ledger.Blocked(resource, owner, Now()) != null) {
                            why = "occupied by " + ledger.Blocked(resource, owner, Now()); reason = "busy";
                            if (occupied == null)
                            {
                                occupied = why + (target["pos"] != null ? " at " + P(JourneyPoint(target["pos"]).AsBlockPos) : "");
                                occupiedAt = target["pos"] != null ? JourneyPoint(target["pos"]) : null;
                            }
                            RecoveryNote("exclude", name + "/" + field + ": " + why, reason); continue;
                        }
                        if (exclusive && !resources.Contains(resource)) resources.Add(resource);
                        if (!ledger.Acquire(resources, owner, Now())) throw new TaskFail("workplace became occupied", "busy");
                        Progress("finding workplace " + name + "/" + field);
                        TaskFail failure = null; walked++;
                        // Explicit anchors keep the original skill's approach geometry.
                        bool hotFurnace=verb=="produce" && (string)order["station"]=="stonecoffinsection";
                        IEnumerable<object> approach = hotFurnace || !passive && ((bool?)need["fixed"] ?? false) ? new object[0] : WorkplaceApproach(need, target);
                        using (var it = approach.GetEnumerator())
                            while (true) {
                                bool more;
                                try { more = it.MoveNext(); } catch (TaskFail f) { failure = f; break; }
                                if (!more) break;
                                if (Seconds >= deadline) throw new TaskFail("workplace search time exhausted", "no_path");
                                if (!ledger.Acquire(resources, owner, Now())) throw new TaskFail("workplace reservation lost", "busy");
                                yield return it.Current;
                            }
                        why = failure == null ? WorkplaceInvalid(need, target, order) : failure.Message;
                        if (why != null) {
                            reason = failure?.Reason ?? "no_path";
                            RecoveryNote("exclude", name + "/" + field + ": " + why, reason);
                            if (exclusive) resources.Remove(resource);
                            ledger.Release(owner); ledger.Acquire(resources, owner, Now());
                            continue;
                        }
                        targets[field] = target;
                        resolved[field] = kind == "entity" ? target["entity"].DeepClone() : target["pos"].DeepClone();
                        break;
                    }
                    if (targets[field] == null && occupied != null && Seconds < queueUntil && !ownFireTried && occupiedAt != null
                        && Seconds - queueStart >= OwnFireAfter)
                    {
                        // Waited long enough at a fire another's food holds: a fire of my own beside it, as a player with
                        // firewood in the bag does (4 firewood build one: firepitConstructable), and the roast goes there.
                        ownFireTried = true;
                        Progress("the fire is taken (" + occupied + ") for " + (int)(Seconds - queueStart) + " s: a fire of my own beside it");
                        var ownAt = new BlockPos[1];
                        var noFire = new string[1];
                        foreach (object s in OwnFireBeside(occupiedAt, order, ownAt, noFire)) yield return s;
                        if (noFire[0] != null) Progress("no fire of my own (" + noFire[0] + "): waiting my turn at the taken one");
                        why = "nothing found"; reason = "blocked"; occupied = null; walked = 0;
                        deadline = Math.Max(deadline, Seconds + 60);
                        goto candidates;
                    }
                    if (targets[field] == null && occupied != null && Seconds < queueUntil)
                    {
                        if (Seconds - queueSaid >= 60)
                        {
                            Progress("the fire is taken (" + occupied + "): waiting my turn, up to "
                                + (int)Math.Max(1, queueUntil - Seconds) + " s more");
                            queueSaid = Seconds;
                        }
                        yield return 4.0;
                        why = "nothing found"; reason = "blocked"; occupied = null; walked = 0;
                        deadline = Math.Max(deadline, Seconds + 60);
                        goto candidates;
                    }
                    if (targets[field] == null && occupied != null && !why.StartsWith("occupied by"))
                    {
                        why = occupied + "; the others: " + why;       // the busy one first: it is the one to wait for
                        reason = "busy";
                    }
                    if (targets[field] == null) throw new TaskFail("workplace " + name + "/" + field + ": " + why
                        + (pending ? "; unfinished work stays at its original target" : "; no usable alternative found"), reason);
                    yield return null;
                }
                // Do not retain partial acquisitions on a resolution failure: the finally
                // releases them. Work starts only after the entire group is verified.
                foreach (JObject need in needs) {
                    string invalid = WorkplaceInvalid(need, (JObject)targets[(string)need["key"]], order);
                    if (invalid != null) throw new TaskFail("workplace changed before work: " + invalid, "blocked");
                }
                if (passive) {
                    if (!pending) ledger.Record(def.Id,name,(JObject)spec["definition"],targets,resources,signature,"ready",Now());
                    job.Status = "workplace " + name + " found and reachable: " + targets.ToString(Newtonsoft.Json.Formatting.None);
                    yield break;
                }
                bool retain = (bool?)spec["retain"] ?? resources.Count > 0;
                ledger.Record(def.Id,name,(JObject)spec["definition"],targets,resources,signature,retain ? "working" : "ready",Now());
                began = retain;
                workplaceUntouched = verb == "roast" || verb == "meal" || verb == "smelt";
                // The original skill executes exactly once. It still checks inventory,
                // station state and process-specific requirements at the moment of use.
                foreach (object step in SkillCore(verb, resolved)) {
                    FollowMovedWork(ledger, needs, targets, resources, resolved, name, (JObject)spec["definition"], signature, retain);
                    if (!ledger.Acquire(resources, owner, Now())) throw new TaskFail("workplace reservation lost during work", "busy");
                    yield return step;
                }
                ledger.Phase(def.Id,name,"ready",Now()); done = true;
            }
            finally {
                ledger.Release(owner);
                if (began && !done) ledger.Phase(def.Id,name,workplaceUntouched ? "ready" : "interrupted",Now());
                workplaceUntouched = false;
            }
        }
    }
}
