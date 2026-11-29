using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;

namespace ClaudeBot
{
    /// <summary>
    /// Wary residents (26.11, the owner for «Проба»: «НПС более обособленные… если игроки слишком сильно понизят с кем-то
    /// репутацию, НПС могут и атаковать их»). One switch per server: claudebots/wary.json ({"on": true} or empty; its numbers
    /// below may be set there). Off (no file, or "on": false) — nothing here runs and every path is as before.
    /// On:
    ///  - a player's misdeed against the village lowers the standing (Deals.cs rep) of the resident who saw it, and the
    ///    village's neighbours hear of it (a share): a theft from the village's stores seen (StoreJournal.cs), a blow, a
    ///    shot, its kept animals struck or killed, its buildings broken (Notices.cs);
    ///  - the village's standing of a player is the mean of its residents' (VillageStanding); a resident goes by the lower
    ///    of its own and the village's (WaryStanding);
    ///  - the body turns on a player — one who struck it on purpose and is no friend, a thief it just saw, one it cannot
    ///    stand who comes close after a warning — with the one fight loop (Defense.cs FightSteps, Fight.Hostile); neighbours
    ///    of the village within 24 m who are no friends of the player come to help; it stops when the player is far off
    ///    (Chase), down, past FightMax, at the world's spawn, or when the body is badly hurt; never at the world's spawn;
    ///  - a bad standing cools by itself a little each game day (CoolPerDay); amends (gifts, deals, the soul's own
    ///    `мнение`) lift it as before;
    ///  - the body shouts it aloud in plain words («Пошёл вон, вор!»); the soul hears the fight and answers in its own words.
    /// The pseudo-player body (EntityPlayerBot) is no EntityPlayer: the game's PvP check (EntityPlayer.ShouldReceiveDamage
    /// with a player cause) never applies to its blows — this switch is what lets it strike players at all.
    /// </summary>
    internal static class WaryRules
    {
        static double readAt = -999;
        static bool on;
        static JObject cfg = new JObject();

        static double RealNow => DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0;

        internal static string FilePath => Path.Combine(GamePaths.DataPath, "claudebots", "wary.json");

        static void Read()
        {
            double now = RealNow;
            if (now - readAt < 15) return;
            readAt = now;
            try
            {
                string p = FilePath;
                if (!File.Exists(p))
                {
                    on = false;
                    cfg = new JObject();
                    return;
                }
                string text = File.ReadAllText(p).Trim();
                JObject o = text.Length == 0 ? new JObject() : JObject.Parse(text);
                on = (bool?)o["on"] ?? true;
                cfg = o;
            }
            catch (Exception)
            {
                // being written just now: as it was
            }
        }

        internal static bool On
        {
            get
            {
                Read();
                return on;
            }
        }

        static double Num(string key, double dflt)
        {
            Read();
            JToken v = cfg[key];
            if (v == null) return dflt;
            try { return (double)v; } catch (Exception) { return dflt; }
        }

        internal static double FriendFrom => Num("friendFrom", 20);     // at or above: a friend — struck by him, it only gets away
        internal static double ThiefBelow => Num("thiefBelow", 10);     // a misdeed just seen and the standing below this: driven off
        internal static double HatedBelow => Num("hatedBelow", -50);    // at or below: warned off when close, then driven off
        internal static double JoinBelow => Num("joinBelow", 10);       // a neighbour below this comes to help against him
        internal static double Near => Num("near", 5);                  // m: «close» for one it cannot stand
        internal static double WarnWait => Num("warnWait", 8);          // s after the warning
        internal static double SpawnSafe => Num("spawnSafe", 50);       // m around the world's spawn: never a fight there
        internal static double Chase => Num("chase", 16);               // m: farther than this, and no blow from him — he is off
        internal static double FightMax => Num("fightMax", 90);         // s at most
        internal static double GiveUp => Num("giveUp", 0.3);            // share of health below which the body does not go on
        internal static double GrudgeFresh => Num("grudgeFresh", 90);   // s: a misdeed seen this recently starts a fight
        internal static double CoolPerDay => Num("coolPerDay", 2);      // a bad standing rises by this each game day
        internal static double VillageShare => Num("villageShare", 0.5);   // the neighbours' share of a misdeed seen
        internal static double Theft => Num("theft", -8);               // a theft seen (more for much)
        internal static double ShotMe => Num("shotMe", -6);
        internal static double AnimalHit => Num("animalHit", -5);
        internal static double AnimalKill => Num("animalKill", -15);
        internal static double BreakBlock => Num("breakBlock", -2);
        internal static double BreakStore => Num("breakStore", -10);
    }

    public partial class ClaudeBotSystem
    {
        readonly Dictionary<string, double> grudgeAt = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
        readonly Dictionary<string, string> grudgeWhy = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        readonly Dictionary<string, double> misdeedAt = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
        readonly Dictionary<string, List<double>> brokenBy = new Dictionary<string, List<double>>(StringComparer.OrdinalIgnoreCase);
        readonly Dictionary<long, double> animalHitAt = new Dictionary<long, double>();
        double nextWaryLook, warnedAt = -999, waryLineAt = -999, coolDay = -1;
        string warnedWho;
        static readonly Random waryRng = new Random();

        static readonly string[] LinesStruck = { "Ах ты так?!", "Ну, держись!", "Сам напросился!" };
        static readonly string[] LinesThief = { "Пошёл вон, вор!", "Положи, где взял!", "Ах ты ворюга!" };
        static readonly string[] LinesHarm = { "Не трожь наше!", "Пошёл вон отсюда!", "Ты что творишь?!" };
        static readonly string[] LinesWarn = { "Уходи отсюда, пока цел.", "Не подходи ко мне.", "Шёл бы ты своей дорогой." };
        static readonly string[] LinesNear = { "Я предупреждал.", "Сказано было — уходи!" };
        static readonly string[] LinesHelp = { "Наших бьют!", "Не трожь его!", "Держись, я иду!" };
        static readonly string[] LinesGone = { "И не возвращайся!", "Вот и проваливай.", "Чтоб духу твоего здесь не было!" };
        static readonly string[] LinesDown = { "Сам напросился.", "Будешь знать." };

        /// <summary>Whether a player at p is near the world's spawn: no fight there, either way.</summary>
        bool NearSpawn(Vec3d p)
        {
            EntityPos s = sapi.World.DefaultSpawnPosition;
            return s != null && p != null && Math.Sqrt(Sq(p.X - s.X) + Sq(p.Z - s.Z)) <= WaryRules.SpawnSafe;
        }

        /// <summary>The other residents of this one's village (none for one of no village).</summary>
        List<ClaudeBotSystem> VillageNeighbours()
        {
            var list = new List<ClaudeBotSystem>();
            int v = def == null ? 0 : VillageOf(def.Id);
            if (v == 0 || mgr == null) return list;
            foreach (ClaudeBotSystem b in mgr.Bots) if (b != this && b.Def != null && VillageOf(b.Def.Id) == v) list.Add(b);
            return list;
        }

        /// <summary>The village's standing of a player: the mean of its residents' (this one's alone without a village).</summary>
        internal double VillageStanding(string player)
        {
            double sum = Rep(player);
            int n = 1;
            foreach (ClaudeBotSystem b in VillageNeighbours())
            {
                sum += b.Rep(player);
                n++;
            }
            return sum / n;
        }

        /// <summary>What this resident goes by toward the player: the lower of its own standing and its village's.</summary>
        internal double WaryStanding(string player) => Math.Min(Rep(player), VillageStanding(player));

        /// <summary>
        /// A player's misdeed against this resident or its village, that it saw (theft, a blow, its animals, its buildings):
        /// its standing falls by delta, the neighbours' by a share of it (they hear of it — once, from the first who saw:
        /// spread=false for the others); grudge — the body may turn on him while it is fresh (HostilePlayer).
        /// </summary>
        internal void Misdeed(string player, double delta, string why, string kind, bool grudge, bool spread = true)
        {
            if (!WaryRules.On || string.IsNullOrEmpty(player) || delta >= 0 || def == null) return;
            AddRep(player, delta, why);
            if (spread && WaryRules.VillageShare > 0)
                foreach (ClaudeBotSystem b in VillageNeighbours()) b.AddRep(player, delta * WaryRules.VillageShare, why + " (" + botName + " told)");
            if (grudge)
            {
                grudgeAt[player] = Seconds;
                grudgeWhy[player] = kind;
            }
            JObject e = Ev("wary");
            e["player"] = player;
            e["kind"] = kind;
            e["delta"] = Math.Round(delta, 1);
            e["rep"] = Math.Round(Rep(player), 1);
            e["village"] = Math.Round(VillageStanding(player), 1);
            Emit(e);
        }

        /// <summary>A theft from the village's store that this resident saw (StoreJournal.cs WriteVisit).</summary>
        internal void WaryTheft(string player, int took, bool first)
        {
            double d = WaryRules.Theft - Math.Min(7, took / 8);
            Misdeed(player, d, "took from our store", "theft", true, first);
            WaryLine(LinesThief);
        }

        /// <summary>A player broke a block in this resident's village, seen (Notices.cs): not the ground, a plant or a tree.</summary>
        internal void WaryBroke(string player, Block block, bool store)
        {
            if (!WaryRules.On || block == null || (!store && NaturalBlock(block))) return;
            if (store)
            {
                Misdeed(player, WaryRules.BreakStore, "broke our store", "theft", true);
                WaryLine(LinesThief);
                return;
            }
            List<double> times;
            if (!brokenBy.TryGetValue(player, out times)) brokenBy[player] = times = new List<double>();
            times.Add(Seconds);
            times.RemoveAll(t => Seconds - t > 60);
            double at;
            if (misdeedAt.TryGetValue("broke:" + player, out at) && Seconds - at < 20) return;     // a wall pulled down: a few at most
            misdeedAt["broke:" + player] = Seconds;
            bool many = times.Count >= 3;
            Misdeed(player, WaryRules.BreakBlock, "broke our building", "harm", many);
            if (many) WaryLine(LinesHarm);
        }

        static bool NaturalBlock(Block b)
        {
            string c = b.Code?.Path ?? "";
            EnumBlockMaterial m = b.BlockMaterial;
            if (m == EnumBlockMaterial.Soil || m == EnumBlockMaterial.Gravel || m == EnumBlockMaterial.Sand || m == EnumBlockMaterial.Leaves
                || m == EnumBlockMaterial.Plant || m == EnumBlockMaterial.Snow || m == EnumBlockMaterial.Ice) return true;
            return c.StartsWith("rock-") || c.StartsWith("log-grown") || c.StartsWith("log-resin") || c.StartsWith("loose")
                || c.StartsWith("crop-") || c.StartsWith("ore-") || c.Contains("mushroom") || c.StartsWith("tallgrass") || c.StartsWith("flower");
        }

        /// <summary>A player struck an animal near this resident (Manager.cs OnInteract): one of the village's own, seen —
        /// a misdeed. True when it was this resident's to see.</summary>
        internal bool WaryAnimalHit(Entity e, IServerPlayer p, bool killed)
        {
            if (!WaryRules.On || bot == null || !bot.Alive || e == null || p?.Entity == null || !IsAnimal(e)) return false;
            if (e.ServerPos.DistanceTo(bot.ServerPos.XYZ) > HelpRange) return false;
            if (!KeptAnimal(e) || !VillageAnimal(e, p.PlayerName)) return false;
            int rays = 0;
            if (!EntitySeen(EyeAt(bot.ServerPos.XYZ), e, ref rays) && !EntitySeen(EyeAt(bot.ServerPos.XYZ), p.Entity, ref rays)) return false;
            double at;
            if (!killed && animalHitAt.TryGetValue(e.EntityId, out at) && Seconds - at < 10) return true;
            animalHitAt[e.EntityId] = Seconds;
            Misdeed(p.PlayerName, killed ? WaryRules.AnimalKill : WaryRules.AnimalHit, killed ? "killed our animal" : "struck our animal", "harm", true);
            WaryLine(LinesHarm);
            return true;
        }

        /// <summary>The animal stands in a place of this resident's village where the player is no member.</summary>
        bool VillageAnimal(Entity e, string player)
        {
            StoreCensus.PlaceHit place = null;
            try { place = StoreCensus.Me?.PlaceAt(e.ServerPos.AsBlockPos); } catch (Exception) { }
            return place != null && place.VillageId > 0 && place.Has(JournalId) && !place.Players.Contains(player);
        }

        /// <summary>From Wounds.cs Hurt: a player's shot or thrown thing struck the body (a blow by hand is HitBy's).</summary>
        internal void WaryShot(EntityPlayer by, DamageSource src)
        {
            if (!WaryRules.On || by?.Player == null || src == null || src.SourceEntity == null || src.SourceEntity == by) return;
            double at;
            string name = by.Player.PlayerName;
            if (misdeedAt.TryGetValue("shot:" + name, out at) && Seconds - at < 3) return;
            misdeedAt["shot:" + name] = Seconds;
            Misdeed(name, WaryRules.ShotMe, "shot me", "struck", false);
            // a shot from afar is on purpose: the reflex sees him as the attacker
            if (SurvivalPlayer(by))
            {
                attacker = by;
                attackerAt = Seconds;
                foeHit[by.EntityId] = Seconds;
                foes[by.EntityId] = by;
            }
        }

        /// <summary>A short shout aloud, at most one in 5 s.</summary>
        void WaryLine(string[] lines)
        {
            if (lines == null || lines.Length == 0 || bot == null || !bot.Alive || Seconds - waryLineAt < 5) return;
            waryLineAt = Seconds;
            try { SayAloud(lines[waryRng.Next(lines.Length)]); } catch (Exception ex) { Log("wary line: " + ex.Message); }
        }

        /// <summary>A bad standing cools each game day by itself (CoolPerDay), toward even: no grudge for ever.</summary>
        void WaryCool()
        {
            double day = Math.Floor(sapi.World.Calendar.TotalDays);
            if (coolDay < 0) { coolDay = day; return; }
            if (day <= coolDay) return;
            double n = Math.Min(5, day - coolDay);
            coolDay = day;
            bool any = false;
            foreach (string k in new List<string>(rep.Keys))
                if (rep[k] < 0)
                {
                    rep[k] = Math.Min(0, rep[k] + WaryRules.CoolPerDay * n);
                    any = true;
                }
            if (any) SaveMemory();
        }

        /// <summary>
        /// From DefendTick, with no fight on: the player the body turns on now, and why («struck», «theft», «harm», «near»),
        /// or null. A friend who strikes it is left to the flight reflex (PlayerDefense.cs).
        /// </summary>
        Entity HostilePlayer(out string why)
        {
            why = null;
            WaryCool();
            if (HealthShare() < WaryRules.GiveUp || NearSpawn(bot.ServerPos.XYZ)) return null;
            Entity a = AttackingPlayer();
            if (a != null)
            {
                if (WaryStanding(PlayerNameOf(a)) < WaryRules.FriendFrom && !NearSpawn(a.ServerPos.XYZ))
                {
                    why = "struck";
                    return a;
                }
                return null;
            }
            if (Seconds < nextWaryLook) return null;
            nextWaryLook = Seconds + 0.5;
            Vec3d eye = EyeAt(bot.ServerPos.XYZ);
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
            {
                EntityPlayer ep = pl?.Entity;
                if (!SurvivalPlayer(ep) || ep.ServerPos.Dimension != bot.ServerPos.Dimension) continue;
                double d = ep.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                if (d > WaryRules.Chase || NearSpawn(ep.ServerPos.XYZ)) continue;
                string n = pl.PlayerName;
                double st = WaryStanding(n);
                int rays = 0;
                double g;
                if (grudgeAt.TryGetValue(n, out g))
                {
                    if (Seconds - g > WaryRules.GrudgeFresh) grudgeAt.Remove(n);
                    else if (st < WaryRules.ThiefBelow && EntitySeen(eye, ep, ref rays))
                    {
                        why = grudgeWhy.TryGetValue(n, out string k) ? k : "harm";
                        grudgeAt.Remove(n);
                        return ep;
                    }
                }
                if (st > WaryRules.HatedBelow || d > WaryRules.Near) continue;
                rays = 0;
                if (!EntitySeen(eye, ep, ref rays)) continue;
                if (warnedWho == n && Seconds - warnedAt >= WaryRules.WarnWait && Seconds - warnedAt < 60)
                {
                    warnedWho = null;
                    why = "near";
                    return ep;
                }
                if (warnedWho != n || Seconds - warnedAt >= 60)
                {
                    warnedWho = n;
                    warnedAt = Seconds;
                    FaceTowards(ep.ServerPos.XYZ);
                    WaryLine(LinesWarn);
                    JObject e = Ev("wary");
                    e["player"] = n;
                    e["kind"] = "warn";
                    e["rep"] = Math.Round(Rep(n), 1);
                    e["village"] = Math.Round(VillageStanding(n), 1);
                    e["msg"] = n + ", whom I cannot stand, came close: I told him to go away; if he stays, I drive him off";
                    Emit(e);
                }
            }
            return null;
        }

        /// <summary>A neighbour is fighting this player: whether this one comes too (no friend of his, not at the spawn).</summary>
        bool WaryJoins(Entity player)
            => WaryStanding(PlayerNameOf(player)) < WaryRules.JoinBelow && !NearSpawn(player.ServerPos.XYZ) && !NearSpawn(bot.ServerPos.XYZ)
               && HealthShare() >= WaryRules.GiveUp;

        /// <summary>The fight with a player begins: the body arms itself and goes at him; the shout fits why.</summary>
        void StartHostile(Entity player, string why, ClaudeBotSystem friend)
        {
            StartFight(player, friend, hostile: why);
            WaryLine(why == "struck" ? LinesStruck : why == "theft" ? LinesThief : why == "near" ? LinesNear : why == "help" ? LinesHelp : LinesHarm);
        }

        /// <summary>The fight event's words for the soul: why the body went at him.</summary>
        string HostileMsg(Fight f)
        {
            string n = f.FoeCode, with = "";          // (StartFight adds «with …»)
            switch (f.Hostile)
            {
                case "struck": return n + " struck me on purpose and is no friend of mine: I fight back" + with;
                case "theft": return "I saw " + n + " steal from our village: I drive him off" + with;
                case "harm": return "I saw " + n + " harm our village (its animals, its buildings): I drive him off" + with;
                case "near": return n + ", whom I cannot stand, stayed close after my warning: I drive him off" + with;
                case "help": return n + " fights " + (f.Helping ?? "a neighbour") + " near me: I came to help" + with;
            }
            return "I drive " + n + " off" + with;
        }

        /// <summary>From FightSteps of a hostile fight: why it ends now, or null.</summary>
        string HostileEnd(Fight f, Entity foe, double d)
        {
            if (NearSpawn(foe.ServerPos.XYZ)) return "gone";
            if (HealthShare() < WaryRules.GiveUp) return "too hard";
            if (Seconds - f.Start > WaryRules.FightMax) return "long";
            if (d > WaryRules.Chase && Seconds - FoeLastHit(foe.EntityId) > 4) return "gone";
            if (f.Anchor != null && foe.ServerPos.XYZ.DistanceTo(f.Anchor) > 2 * WaryRules.Chase) return "gone";
            return null;
        }

        /// <summary>From EndFight: the last word of a hostile fight.</summary>
        void HostileOver(Fight f, string res)
        {
            if (res == "gone") WaryLine(LinesGone);
            else if (res == "killed") WaryLine(LinesDown);
        }

        /// <summary>
        /// Test only (claudebot-debug.txt): debugwary player=Name delta=-10 kind=theft — a misdeed seen, as the journal or a blow
        /// would tell it; debugwary entity=id why=theft — the drive-off fight at a creature standing in for a player (a
        /// player needs a game client); debugwary — the standings and the switch.
        /// </summary>
        string DebugWary(JObject o)
        {
            NeedBot();
            if (!WaryRules.On) throw new TaskFail("wary is off on this server (claudebots/wary.json)");
            string player = (string)o["player"];
            if (!string.IsNullOrEmpty(player) && o["delta"] != null)
            {
                Misdeed(player, (double)o["delta"], (string)o["why"] ?? "took from our store", (string)o["kind"] ?? "theft", (bool?)o["grudge"] ?? true);
                return player + ": mine " + Math.Round(Rep(player), 1) + ", the village's " + Math.Round(VillageStanding(player), 1);
            }
            long id;
            if (long.TryParse((string)o["entity"], out id))
            {
                Entity t = sapi.World.GetEntityById(id);
                if (t == null || !t.Alive) throw new TaskFail("#" + id + " is not here alive");
                if (fight != null) throw new TaskFail("fighting " + fight.FoeCode + " already");
                StartHostile(t, (string)o["why"] ?? "theft", null);
                return "driving #" + id + " " + t.Code.Path + " off (" + fight?.Hostile + ")";
            }
            return WaryJson().ToString(Newtonsoft.Json.Formatting.None);
        }

        /// <summary>For the state file: this resident's and its village's standing of each player it has one of.</summary>
        JObject WaryJson()
        {
            var o = new JObject();
            foreach (string k in rep.Keys)
                o[k] = new JObject { ["rep"] = Math.Round(Rep(k)), ["village"] = Math.Round(VillageStanding(k)), ["level"] = RepLevel(WaryStanding(k)) };
            return o;
        }
    }
}
