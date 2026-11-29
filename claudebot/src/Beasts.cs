using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.API.Util;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// What a creature does when struck (or to whoever comes near), read from its own type in the game — its taskai
    /// («meleeattack», «seekentity» aimed at players) and its emotion states («aggressiveondamage», «alarmherdondamage») — as a
    /// careful player knows the beasts of the land (e186, 17.11 «Проба», Медная Гавань: a wild bighorn ewe came to the grain in
    /// a pit trap two blocks deep inside the hens' pen; the routine sent Евдокия with a knife to slaughter it, she struck it from
    /// the rim, it struck back — 6 a blow, three of her 15 — and killed her twice in a minute; docs/game-facts.md «Звери, что
    /// бьют в ответ»).
    /// The game's creatures aim at players only (entityCodes "player"; a bot's body is "playerbot" while the switch
    /// «Мобы на жителей» is off, "player" while on: AsPlayer.cs). With it off a resident is struck
    /// when it struck the beast or one of its herd (retaliateAttacks, alarmherdondamage), not for coming near.
    ///   AngryChance — how likely it turns on the one that struck it (a ram 0.95, a ewe 0.75, a buck or a he-goat 0.5, a doe
    ///     or a she-goat 0: they flee); Angry — how far it chases him then (20 m, for 30 s).
    ///   Blow — its melee blow; Cooldown — between blows; Step — how high it climbs (a sheep 2.1: a pit two deep does not
    ///     hold it); Charge — how near a PLAYER may come before it runs at him unprovoked (wild sheep and boars 7 m, wolves
    ///     9/15, a moose 20): here only to tell a predator (it hunts its foe down) from a beast that keeps to its ground.
    /// Used: the hunt (Hunting.cs: game that fights back, a pit that does not hold it, out of its reach once it hits hard), the
    /// body struck by one stronger than it (Defense.cs: out of its reach instead of a fight it loses), and the village's ledger
    /// of beasts that struck a resident (claudebots/dangers.json, DangerKeep): no going to them — the pen gate, the walk's goal
    /// (Doors.cs, Skills.cs WalkTo), the way's cost (DangerCost, Linger.cs) — and the souls are told (scene.py).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        sealed class Temper
        {
            public double Charge;               // unprovoked: runs at a player this near
            public int ChargeGen = int.MaxValue;
            public double Angry;                // struck: chases this far (while angry)
            public double AngryChance;          // struck: turns on the striker with this chance
            public float Blow;                  // its melee blow at a player
            public double Cooldown = 2;         // s between its blows (the middle of its min..max)
            public float Step = 1.1f;           // the height it climbs
            public float Hp;
            public double Flees;                // struck at any health: runs off with this chance (a hyena 0.8)
        }

        /// <summary>The chance a blow sends it off: its «fleeondamage» state at any health (not only «whenHealthRelBelow», a
        /// wolf's last stand), less the chance a stronger state of the same slot takes the blow first («aggressiveondamage» of
        /// a ram: 0.95 — it turns on the striker, it does not run). A spotted hyena (fleeondamage 0.8, nothing above it) — 0.8.</summary>
        static double FleeChance(JsonObject[] states, string code)
        {
            double best = 0;
            foreach (JsonObject f in states)
            {
                if (f["code"].AsString(null) != "fleeondamage" || f["whenHealthRelBelow"].Exists) continue;
                double p = TaskNumber(f, "chance", code, 1), prio = f["priority"].AsDouble(0);
                int slot = f["slot"].AsInt(0);
                foreach (JsonObject o in states)
                {
                    string oc = o["code"].AsString(null);
                    if (o == f || oc == "fleeondamage" || oc == null || !oc.EndsWith("ondamage") || o["whenHealthRelBelow"].Exists) continue;
                    if (o["slot"].AsInt(0) == slot && o["priority"].AsDouble(0) > prio) p *= 1 - TaskNumber(o, "chance", code, 1);
                }
                best = Math.Max(best, p);
            }
            return best;
        }

        static readonly Dictionary<string, Temper> tempers = new Dictionary<string, Temper>();

        static bool AimsAtPlayers(JsonObject task)
        {
            string[] codes = null;
            try { codes = task["entityCodes"].AsArray<string>(null); } catch (Exception) { }
            if (codes == null) return false;
            foreach (string c in codes) if (c != null && (c == "player" || c.StartsWith("player"))) return true;
            return false;
        }

        /// <summary>A number of the json's (resolved for this variant, or by its *ByType — the first key that matches).</summary>
        static double TaskNumber(JsonObject task, string key, string code, double fallback)
        {
            if (task[key].Exists) return task[key].AsDouble(fallback);
            JsonObject by = task[key + "ByType"];
            if (by.Exists && by.Token is JObject o)
                foreach (var kv in o)
                    try { if (WildcardUtil.Match(kv.Key, code)) return (double)kv.Value; } catch (Exception) { }
            return fallback;
        }

        Temper TemperOf(Entity e)
        {
            if (e?.Code == null || e.Properties == null) return null;
            string code = e.Code.ToShortString();
            Temper t;
            if (tempers.TryGetValue(code, out t)) return t;
            t = new Temper();
            try
            {
                JsonObject[] bh = e.Properties.Server?.BehaviorsAsJsonObj;
                if (bh != null)
                    foreach (JsonObject b in bh)
                    {
                        string bc = b["code"].AsString(null);
                        if (bc == "controlledphysics") t.Step = b["stepHeight"].AsFloat(t.Step);
                        else if (bc == "health") t.Hp = (float)TaskNumber(b, "maxhealth", code, t.Hp);
                        else if (bc == "emotionstates" && b["states"].Exists)
                        {
                            JsonObject[] states = b["states"].AsArray();
                            foreach (JsonObject s in states)
                                if (s["code"].AsString(null) == "aggressiveondamage")
                                    t.AngryChance = Math.Max(t.AngryChance, TaskNumber(s, "chance", code, 1));
                            t.Flees = FleeChance(states, code);
                        }
                        if (bc != "taskai" || !b["aitasks"].Exists) continue;
                        foreach (JsonObject task in b["aitasks"].AsArray())
                        {
                            string tc = task["code"].AsString(null);
                            if (!AimsAtPlayers(task)) continue;
                            string when = task["whenInEmotionState"].AsString(null);
                            if (tc == "meleeattack")
                            {
                                float dmg = (float)TaskNumber(task, "damage", code, 0);
                                if (dmg > t.Blow)
                                {
                                    t.Blow = dmg;
                                    t.Cooldown = (TaskNumber(task, "mincooldown", code, 1500) + TaskNumber(task, "maxcooldown", code, 1500)) / 2000.0;
                                }
                            }
                            else if (tc == "seekentity")
                            {
                                double r = TaskNumber(task, "seekingRange", code, 25);
                                if (when == null)
                                {
                                    if (r > t.Charge)
                                    {
                                        t.Charge = r;
                                        t.ChargeGen = task["maxGeneration"].Exists ? task["maxGeneration"].AsInt(int.MaxValue) : int.MaxValue;
                                    }
                                }
                                else if (when == "aggressiveondamage") t.Angry = Math.Max(t.Angry, r);
                            }
                        }
                    }
            }
            catch (Exception ex) { Log("temper of " + code + ": " + ex.Message); }
            if (t.Blow <= 0) { t.Charge = 0; t.AngryChance = 0; }       // seeks a player but strikes none
            tempers[code] = t;
            return t;
        }

        static int GenerationOf(Entity e)
        {
            int g = e.WatchedAttributes.GetInt("generation", 0);
            if (e.Properties?.Attributes?.IsTrue("tamed") == true) g += 10;     // as the game's AiTaskBaseTargetable counts it
            return g;
        }

        /// <summary>How near a player may come before this creature runs at him unprovoked (0: it does not).</summary>
        double ChargeRange(Entity e)
        {
            if (e == null || !e.Alive || !(e is EntityAgent) || e is EntityPlayer || e is EntityPlayerBot) return 0;
            Temper t = TemperOf(e);
            if (t == null || t.Charge <= 0 || GenerationOf(e) > t.ChargeGen) return 0;
            return t.Charge;
        }

        float BlowOf(Entity e) => TemperOf(e)?.Blow ?? 0;

        /// <summary>Struck, it turns on the striker and hurts (a ram, a ewe, a buck, a he-goat, a boar, a moose, a bear — not
        /// a doe, a she-goat, a fox or a hen: they flee or bite for little).</summary>
        bool FightsHard(Entity e)
        {
            Temper t = IsAnimal(e) ? TemperOf(e) : null;
            return t != null && t.Blow >= 4 && t.AngryChance >= 0.5 && t.Hp >= 10;
        }

        /// <summary>Whether the beast is in its angry state now (struck: it chases the striker, for a while).</summary>
        static bool Angry(Entity e)
        {
            try { return e.GetBehavior<EntityBehaviorEmotionStates>()?.IsInEmotionState("aggressiveondamage") == true; }
            catch (Exception) { return false; }
        }

        /// <summary>
        /// A beast not to go near now: one that hurts (a blow of 2 and more) and is angry, or struck a resident lately (the
        /// village's ledger) — a ewe that killed one at the pen is left alone there for a while, as a careful player keeps
        /// off a ram that has just thrown him.
        /// </summary>
        bool Fierce(Entity e)
        {
            if (!IsAnimal(e) || BlowOf(e) < 2) return false;
            if (Angry(e)) return true;
            DangersLoad();
            JObject o;
            return dangers.TryGetValue(e.EntityId, out o) && (double?)o["until"] > Now() && (string)o["how"] == "struck";
        }

        /// <summary>The attack power of the best blow the bot carries (the hand, the bag; bows and slings are no club).</summary>
        float BestBlowPower()
        {
            float top = 0.5f;
            System.Func<ItemStack, float> power = st =>
            {
                if (st == null || st.Collectible == null) return 0;
                string k = RangedKind(st);
                if (k == "bow" || k == "sling" || PlayerOnlyInHand(st)) return 0;
                try { return st.Collectible.GetAttackPower(st); } catch (Exception) { return 0; }
            };
            top = Math.Max(top, power(bot?.RightHandItemSlot?.Itemstack));
            for (int i = 0; i < bag.Count; i++) if (!bag[i].Empty) top = Math.Max(top, power(bag[i].Itemstack));
            return top;
        }

        /// <summary>
        /// It kills the body before the body kills it, blow for blow (its blow and pace from its type, its health now; the
        /// body's health now and its best blow, a swing about a second): a ewe (6 a blow, 17) against a resident with a knife
        /// (15, ~1.7 a blow) — three blows of hers, ten of his.
        /// </summary>
        bool Outmatches(Entity e)
        {
            Temper t = TemperOf(e);
            if (t == null || t.Blow <= 0 || bot == null) return false;
            float mine = HealthNow(), its = HealthOf(e);
            if (mine <= t.Blow) return true;
            double itsTime = (Math.Ceiling(mine / t.Blow) - 1) * t.Cooldown + 0.8;
            double blows = Math.Ceiling(Math.Max(0.1f, its) / BestBlowPower());
            // A beast that runs off when struck (a hyena: 4 of 5 blows send it away for 15 s) is over after a blow or two that
            // land, not after its whole health — and stepping out of its reach does not work: it runs faster than the body
            // (26.11 «Проба» e4: Федот stepped back from a hyena twice, 6 a blow at 15 hp, and died both times «before I got out
            // of its reach»). The blows that land: by the best weapon's reach (a spear lands each, a knife three in four).
            if (t.Flees >= 0.5) blows = Math.Min(blows, Math.Ceiling(1 / t.Flees) / BestReachShare());
            double myTime = blows * 1.05;
            return itsTime <= myTime;
        }

        /// <summary>The share of blows that land with the longest-reaching weapon carried (min(1, reach / 2), as TakeBestWeapon
        /// counts it): a spear 1, an axe or a club 1, a knife, a shovel or the bare hand 0.75.</summary>
        double BestReachShare()
        {
            double top = Math.Min(1.0, GlobalConstants.DefaultAttackRange / 2.0);
            System.Func<ItemStack, double> share = st =>
            {
                if (st == null || st.Collectible == null) return 0;
                string k = RangedKind(st);
                if (k == "bow" || k == "sling" || PlayerOnlyInHand(st)) return 0;
                try { if (st.Collectible.GetAttackPower(st) < 0.5f) return 0; } catch (Exception) { return 0; }
                try { return Math.Min(1.0, st.Collectible.GetAttackRange(st) / 2.0); } catch (Exception) { return 0; }
            };
            top = Math.Max(top, share(bot?.RightHandItemSlot?.Itemstack));
            for (int i = 0; i < bag.Count; i++) if (!bag[i].Empty) top = Math.Max(top, share(bag[i].Itemstack));
            return Math.Max(0.1, top);
        }

        /// <summary>A pen (small closed ground) the cell is on, or null.</summary>
        Ground PenAt(BlockPos c)
        {
            Ground g = GroundFrom(c, PenMaxCells);
            return g == null || g.Cells.Count > PenSmallCells * 4 ? null : g;
        }

        /// <summary>The fiercest beast on that ground (by its blow), or null.</summary>
        Entity FierceOn(Ground g)
        {
            if (g == null) return null;
            AnimalsOn(g);
            Entity worst = null;
            foreach (Entity a in g.Animals) if (Fierce(a) && (worst == null || BlowOf(a) > BlowOf(worst))) worst = a;
            return worst;
        }

        /// <summary>A deliberate meeting with beasts: the hunt (its own rules for game that fights back) or the body's fight.</summary>
        bool BeastsMeant => fight != null || job != null && job.Verb == "hunt";

        string BeastWords(Entity e)
        {
            DangersLoad();
            JObject o;
            bool struck = dangers.TryGetValue(e.EntityId, out o) && (string)o["how"] == "struck";
            return e.Code.ToShortString() + " #" + e.EntityId + " at " + P(e.ServerPos.XYZ)
                + (Angry(e) ? " is angry" : "") + (struck ? (Angry(e) ? " and" : "") + " struck " + ((string)o["who"] ?? "one of us") + " lately" : "")
                + "; it strikes for " + N(BlowOf(e)) + " (I have " + N(HealthNow()) + " of " + N(MaxHealthNow()) + ")";
        }

        float MaxHealthNow()
        {
            var h = bot?.WatchedAttributes.GetTreeAttribute("health");
            return h == null ? 0 : h.GetFloat("maxhealth");
        }

        const double DangerNear = 6;            // m: no walking to within this of a beast not to go near (out of its pen)

        /// <summary>
        /// The walk's goal on ground held by a beast not to go near (a pen with the ewe that struck a resident in it), or
        /// within DangerNear of one in open country: why not to go there now, or null. The hunt and the fight go on their
        /// own terms.
        /// </summary>
        string BeastAtGoal(Vec3d target)
        {
            if (bot == null || BeastsMeant || target == null) return null;
            BlockPos c = FeetCell(target);
            Ground pen = PenAt(c);
            Entity beast = pen != null ? FierceOn(pen) : null;
            if (beast == null && pen == null)
            {
                double best = double.MaxValue;
                foreach (Entity e in sapi.World.GetEntitiesAround(target, 16, 6, en => IsAnimal(en)))
                {
                    double d = e.ServerPos.DistanceTo(target);
                    if (d > DangerNear || d >= best || !Fierce(e)) continue;
                    if (PenAt(FeetCell(e.ServerPos.XYZ)) != null) continue;      // behind a fence of its own
                    best = d;
                    beast = e;
                }
            }
            if (beast == null) return null;
            NoteDanger(beast, pen != null ? "in the pen" : "near");
            return (pen != null ? "into the pen at " + P(target) + ": " : "to " + P(target) + ": ") + BeastWords(beast)
                + " — I keep away from it as a careful player would: feed over the fence from outside, wait till it has calmed"
                + " or gone (or is taken out with a spear from outside), or do other work meanwhile";
        }

        // ---- the village's ledger of dangerous beasts (claudebots/dangers.json, shared by the bots of this server) ----

        const double DangerKeep = 1800;         // real s: a beast that struck a resident is remembered this long after its last blow
        const double DangerAngryKeep = 120;     // one only met angry (its anger lasts 30 s): this long
        static readonly Dictionary<long, JObject> dangers = new Dictionary<long, JObject>();
        static bool dangersLoaded;

        static string DangersPath => Path.Combine(GamePaths.DataPath, "claudebots", "dangers.json");

        static void DangersLoad()
        {
            if (dangersLoaded) return;
            dangersLoaded = true;
            try
            {
                if (!File.Exists(DangersPath)) return;
                if (JObject.Parse(File.ReadAllText(DangersPath))["places"] is JArray a)
                    foreach (JToken t in a)
                        if (t is JObject o && o["id"] != null && (double?)o["until"] > Now()) dangers[(long)o["id"]] = o;
            }
            catch (Exception) { }
        }

        static void DangersSave()
        {
            try
            {
                var a = new JArray();
                foreach (JObject o in dangers.Values) a.Add(o);
                string tmp = DangersPath + ".tmp";
                File.WriteAllText(tmp, new JObject { ["t"] = Math.Round(Now()), ["places"] = a }.ToString());
                if (File.Exists(DangersPath)) File.Delete(DangersPath);
                File.Move(tmp, DangersPath);
            }
            catch (Exception) { }
        }

        /// <summary>The beast and its place into the ledger (or its time there renewed): how — "struck" (it struck a
        /// resident), "in the pen" / "near" (met angry or struck before, where a walk was going).</summary>
        void NoteDanger(Entity beast, string how)
        {
            if (beast == null) return;
            DangersLoad();
            Temper t = TemperOf(beast);
            Ground pen = PenAt(FeetCell(beast.ServerPos.XYZ));
            JObject was;
            bool fresh = !dangers.TryGetValue(beast.EntityId, out was);
            var o = new JObject
            {
                ["id"] = beast.EntityId,
                ["by"] = beast.Code.ToShortString(),
                ["at"] = new JArray(Math.Round(beast.ServerPos.X, 1), Math.Round(beast.ServerPos.Y, 1), Math.Round(beast.ServerPos.Z, 1)),
                ["r"] = DangerNear,
                ["blow"] = Math.Round(t?.Blow ?? 0, 1),
                ["chase"] = Math.Round(t?.Angry ?? 0),
                ["how"] = how,
                ["who"] = def?.Name,
                ["t"] = Math.Round(Now()),
                ["until"] = Math.Round(Now() + (how == "struck" ? DangerKeep : DangerAngryKeep)),
                ["first"] = fresh ? Math.Round(Now()) : (was["first"] ?? was["t"])
            };
            if (pen != null) o["pen"] = new JArray(pen.X1, pen.Z1, pen.X2, pen.Z2);
            if (!fresh && (string)was["how"] == "struck" && how != "struck")
            {
                o["how"] = "struck";                // the worst said stays, and who was struck
                o["who"] = was["who"];
                o["until"] = was["until"];          // only a blow renews its time
            }
            dangers[beast.EntityId] = o;
            if (fresh || Now() - ((double?)was["t"] ?? 0) > 30 || how == "struck") DangersSave();
        }

        /// <summary>The beasts still dangerous: past their time, or dead, are let go.</summary>
        List<JObject> LiveDangers()
        {
            DangersLoad();
            var live = new List<JObject>();
            var gone = new List<long>();
            double now = Now();
            foreach (var kv in dangers)
            {
                if ((double?)kv.Value["until"] < now) { gone.Add(kv.Key); continue; }
                Entity e = sapi.World.GetEntityById(kv.Key);
                if (e != null && !e.Alive) { gone.Add(kv.Key); continue; }
                live.Add(kv.Value);
            }
            if (gone.Count > 0)
            {
                foreach (long k in gone) dangers.Remove(k);
                DangersSave();
            }
            return live;
        }

        // ---- the way round a beast not to go near (Linger.cs) ----

        const double DangerCellCost = 4;        // m more for a step near it: a way round ~40 m longer is taken
        readonly List<double[]> dangerCircles = new List<double[]>();     // [x, z, r]
        double dangerCirclesAt = -999;

        /// <summary>The beasts not to go near, about the bot now (loaded: where they are; the ledger's others: where they were
        /// met), circles of DangerNear round them, each 2 s.</summary>
        void DangerCirclesNow()
        {
            if (Seconds - dangerCirclesAt < 2 || bot == null) return;
            dangerCirclesAt = Seconds;
            dangerCircles.Clear();
            if (BeastsMeant) return;
            foreach (JObject o in LiveDangers())
            {
                if (!(o["at"] is JArray a) || a.Count < 3) continue;
                Entity e = sapi.World.GetEntityById((long)o["id"]);
                if (e != null && !Fierce(e)) continue;
                double x = e != null ? e.ServerPos.X : (double)a[0], z = e != null ? e.ServerPos.Z : (double)a[2];
                if (Sq(x - bot.ServerPos.X) + Sq(z - bot.ServerPos.Z) > 96 * 96) continue;
                dangerCircles.Add(new[] { x, z, (double?)o["r"] ?? DangerNear });
            }
            foreach (Entity e in sapi.World.GetEntitiesAround(bot.ServerPos.XYZ, 48, 12, en => IsAnimal(en)))
                if (!dangers.ContainsKey(e.EntityId) && Angry(e) && BlowOf(e) >= 2) dangerCircles.Add(new[] { e.ServerPos.X, e.ServerPos.Z, DangerNear });
        }

        /// <summary>A point of the way near a beast not to go near (its waypoints and the middles between them).</summary>
        bool WayInDanger(List<Vec3d> way)
        {
            if (way == null || dangerCircles.Count == 0) return false;
            for (int i = 1; i < way.Count - 1; i++)
            {
                Vec3d a = way[i - 1], b = way[i];
                if (DangerCost((int)Math.Floor(b.X), (int)Math.Floor(b.Z)) > 0
                    || DangerCost((int)Math.Floor((a.X + b.X) / 2), (int)Math.Floor((a.Z + b.Z) / 2)) > 0) return true;
            }
            return false;
        }

        /// <summary>How much more a step into the column costs for the beasts about it (0: none near).</summary>
        double DangerCost(int x, int z)
        {
            if (dangerCircles.Count == 0) return 0;
            double cost = 0;
            foreach (double[] c in dangerCircles)
                if (Sq(x + 0.5 - c[0]) + Sq(z + 0.5 - c[1]) <= c[2] * c[2]) cost += DangerCellCost;
            return cost;
        }
    }
}
