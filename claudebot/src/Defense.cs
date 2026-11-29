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
    /// <summary>
    /// The body fights back, as a player does (25.10: «защита от зверей»). A creature that strikes the bot — a
    /// wolf, a bear, a boar, a buck, a drifter — is turned to and struck with the best weapon carried (the item's own attack
    /// power and reach; bare hands with nothing better), a bow or a sling loosed at it while it is off at range, until it is
    /// dead or has gone off; then what was in the hand goes back into it and the work goes on from where it was paused (the
    /// job waits, as it waits while the bot comes up for air). No flight: monsters, wolves and storms are still no reason to
    /// drop the work (15.10) — the beast that strikes is fought, as a player fights it (a wolf runs faster than one walks
    /// and gives up only after 30 s without a blow from its foe; below 30 % of its health it flees itself).
    /// Neighbours of the same village within 24 m come and strike the one that set on theirs (village.json "members"; the
    /// base's residents are one village). Never the village's own animals (a ram in its pen stays a ram), never a player or
    /// a bot. Events {"type": "fight", "state": "start"|"end", by, byId, d, with, result, blows, hits, helping…}; the state's
    /// "fight" / "lastFight" for the soul's «Сейчас» (scene.py). The file claudebots/no-defense turns it off.
    /// The game's creatures pick only players to hunt ("player" in their aitasks); a bot they strike when it struck them, or
    /// one of theirs (retaliateAttacks, a herd's buck), and only near a player (their minds think only then).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double FoeFresh = 6;          // a blow this recent starts the fight
        const double HelpRange = 24;        // neighbours this near come to help
        const double FightLongest = 180;

        sealed class Fight
        {
            public Entity Foe, Body;
            public string FoeCode, Helping, Result, With;
            public ClaudeBotSystem Friend;
            public double Start, Wait;
            public int Blows, Hits, WalkFails;
            public int Backsteps;
            public int WolfSide = 1, WolfManeuvers, WolfJumpDodges;
            public double? WolfJumpHeading;
            public bool WolfJumpDodged;
            public List<Vec3d> TerrainRoute;
            public int TerrainWaypoint, TerrainRoutes, TerrainWaypoints;
            public double TerrainRetryAt, TerrainUntil;
            public float Dealt, HpStart;
            public ItemStack HandWas;
            public IEnumerator<object> Steps;
            public readonly List<string> Helpers = new List<string>();
            public readonly ShotTally Shots = new ShotTally();
            public string ShotKind;
            public string Volley;           // the ranged weapon the mind chose for it (CombatWeapons.cs): bow, sling, spear
            public bool Picking;            // after it: what was loosed at it picked up
            public bool Retreat;            // out of the reach of one stronger than the body, not a fight (Beasts.cs)
            public bool Ordered;            // the body chose it (attack, a hunt): not ended by the foe letting up, no neighbours called
            public bool Hunt;               // a hunt's prey that fights back (Hunting.cs): left when it gets too hard (PreyTooHard)
            public int Misses;              // lunges that did not reach it or met a wall
            public bool Player;             // the foe is a player (an order, or the reflex: PlayerDefense.cs)
            public string Hostile;          // a wary resident drives a player off (Wary.cs): why — struck, theft, harm, near, help
            public Vec3d ProjectileDodge;
            public double ProjectileDodgeUntil, NextCoverLook, CoverHoldUntil;
            public long DodgedProjectile;
            public int ProjectileDodges, CoverMoves;
            // Safety (CombatSafety.cs): what it has done to the body, and why the body stopped pressing the fight.
            public int HitsTaken;
            public float MaxHitTaken;
            public double NoLaneSince = -1, NoLaneSeen = -1;    // a step out of its reach wanted and no footing for one: since, last seen
            public int SpotSteps;           // steps to a clear blow since the last one struck (CombatTerrain.cs BlowSpot)
            public double ApproachBest = double.MaxValue, ApproachBestAt = -1;
            public string Unsafe;           // set: the body only gets away now (blows while it is on the body), never walks at it
            public double UnsafeAt;
            public double RoomOffset, RoomUntil;    // the way back with the most room (Combat.cs CombatDirection)
            public int RoomSide = 1;
            // Several of them (CombatField.cs, CombatTeam.cs).
            public int Most, Switches, GroupSteps, FleeStuck, HomeTries;
            public double NextHomeLook;
            public double GroupAngle, GroupUntil, SwitchAt, CallAt;
            public Vec3d Anchor;            // where the fighting began: it keeps to about there
            public double Judge;            // this fight's misjudging of the beasts' reach (CombatSkill.cs)
            public double AirSince = -1;    // the foe seen off the ground: noticed from then (a leap)
        }

        readonly Dictionary<long, double> foeHit = new Dictionary<long, double>();      // creature id -> its last blow
        readonly Dictionary<long, Entity> foes = new Dictionary<long, Entity>();
        Fight fight;
        JObject lastFight;
        double lastFightEnd = -999;
        bool finishFightOrder;
        long huntPreyId;                    // the hunt's own prey: the hunt strikes it (Hunting.cs)
        Entity helpFoe;
        ClaudeBotSystem helpFriend;
        double helpAsked;

        static Dictionary<int, int> villageOfBot;
        static double villageRead = -999;

        bool DefenseOff => FlagFiles.On("no-defense");      // (looked at once every 2 s: FolderWatch.cs)

        /// <summary>A creature that may be fought back: alive, an animal or a monster, not a player, a bot, nor the village's own.</summary>
        bool Foe(Entity e) => e is EntityAgent && e.Alive && !(e is EntityPlayer) && !(e is EntityPlayerBot) && !KeptAnimal(e)
            && e.WatchedAttributes.GetInt("generation", 0) == 0;

        readonly Dictionary<long, double> beastHit = new Dictionary<long, double>();    // any animal (kept ones too) -> its last blow
        readonly Dictionary<long, Entity> beastsHit = new Dictionary<long, Entity>();
        double lastRetreatEnd = -999;

        /// <summary>From Wounds.cs Hurt: who struck the body.</summary>
        void NoteFoe(Entity by, DamageSource src)
        {
            if (by == null || src == null || src.Type == EnumDamageType.Heal) return;
            if (IsAnimal(by))
            {
                beastHit[by.EntityId] = Seconds;
                beastsHit[by.EntityId] = by;
            }
            if (!Foe(by)) return;
            struckAt = Seconds;
            foeHit[by.EntityId] = Seconds;
            foes[by.EntityId] = by;
        }

        /// <summary>From Wounds.cs Hurt: a blow (or a shot) of the creature the body is fighting, counted for the safety check.</summary>
        void NoteFightHurt(Entity by, float dmg)
        {
            Fight f = fight;
            if (f == null || by == null || dmg <= 0) return;
            if (f.Foe != by && !(Grouped(f) && Foe(by))) return;
            struckAt = Seconds;
            f.HitsTaken++;                      // (whoever of them struck: it is hurt all the same)
            if (f.Foe == by && dmg > f.MaxHitTaken) f.MaxHitTaken = dmg;
        }

        internal double FoeLastHit(long id)
        {
            double t;
            return foeHit.TryGetValue(id, out t) ? t : -999;
        }

        internal Entity Body => bot;

        /// <summary>The village of a bot by village.json (0: the base, or none), read again each minute.</summary>
        static int VillageOf(int botId)
        {
            double now = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0;
            if (villageOfBot == null || now - villageRead > 60)
            {
                villageRead = now;
                var map = new Dictionary<int, int>();
                try
                {
                    string p = Path.Combine(GamePaths.DataPath, "claudebots", "village.json");
                    if (File.Exists(p) && JObject.Parse(File.ReadAllText(p))["members"] is JObject m)
                        foreach (var kv in m)
                        {
                            int id;
                            if (int.TryParse(kv.Key, out id)) map[id] = (int?)(kv.Value as JObject)?["village"] ?? 0;
                        }
                }
                catch (Exception) { if (villageOfBot != null) return villageOfBot.TryGetValue(botId, out int was) ? was : 0; }
                villageOfBot = map;
            }
            int v;
            return villageOfBot.TryGetValue(botId, out v) ? v : 0;
        }

        /// <summary>A neighbour is set on by foe: this one comes to help if near, of the same village, and free to.</summary>
        internal void HelpAsked(Entity foe, ClaudeBotSystem friend)
        {
            if (bot == null || !bot.Alive || fight != null || def == null) return;
            if (bot.ServerPos.DistanceTo(friend.Body.ServerPos.XYZ) > HelpRange) return;
            if (VillageOf(def.Id) != VillageOf(friend.Def.Id)) return;
            if (TooHurtToHelp(foe)) return;     // one more blow would be its death: it is no help
            helpFoe = foe;
            helpFriend = friend;
            helpAsked = Seconds;
        }

        /// <summary>
        /// Each job tick: a fight going on, or one to start (a fresh blow from a creature, a neighbour's call). True while
        /// fighting: the job waits.
        /// </summary>
        bool DefendTick()
        {
            if (fight != null && fight.Body != bot) fight = null;          // a new body: that fight is over
            // Let AwaitFight consume the completed result before a still-aiming foe can pause the same order again.
            if (fight == null && finishFightOrder) { finishFightOrder = false; return false; }
            if (fight != null && fight.Picking && FreshFoe() != null) EndFight();     // struck again while picking up: fought first
            if (fight == null)
            {
                // Struck by a beast stronger than the body (a wild ram, a ewe: Beasts.cs) — out of its reach, not a fight it
                // loses, and not on with the work there (e186).
                Entity stronger = bot.MountedOn == null ? StrongerBeast() : null;
                if (stronger != null)
                {
                    StartFight(stronger, null, false, true);
                    return true;
                }
                // A wary resident turns on a player (Wary.cs; only with claudebots/wary.json on).
                TickWatch.Part("defence: wary");
                if (WaryRules.On && !DefenseOff && bot.MountedOn == null)
                {
                    string why;
                    Entity hostile = HostilePlayer(out why);
                    if (hostile != null)
                    {
                        StartHostile(hostile, why, null);
                        return true;
                    }
                }
                // A player struck on purpose (PlayerDefense.cs; the reflex only with claudebots/player-defense on).
                TickWatch.Part("defence: player");
                Entity player =PlayerDefenseOn && !DefenseOff && bot.MountedOn == null ? AttackingPlayer() : null;
                if (player != null)
                {
                    StartFight(player, null, playerFlight: true);
                    return true;
                }
                TickWatch.Part("defence: charge");
                Entity charging = Seconds >= nextChargeLook ? ChargingFoe() : null;
                if (charging != null && !DefenseOff && bot.MountedOn == null)
                {
                    StartFight(charging, null, true, ShouldRetreat(charging));
                    return true;
                }
                TickWatch.Part("defence: group, foe");
                Threat next = !DefenseOff && bot.MountedOn == null ? NextOfGroup() : null;
                if (next != null)
                {
                    StartFight(next.Foe, next.AtMe ? null : next.AtMate, next.AtMe);
                    return true;
                }
                if (foeHit.Count == 0 && helpFoe == null) return false;
                if (DefenseOff || bot.MountedOn != null) { foeHit.Clear(); helpFoe = null; return false; }
                Entity foe = FreshFoe();
                ClaudeBotSystem friend = null;
                if (foe == null && helpFoe != null)
                {
                    // (a player only on a deliberate attack — the only one a neighbour calls for — and with the reflex on)
                    if (Seconds - helpAsked < 15 && (Foe(helpFoe) || PlayerDefenseOn && SurvivalPlayer(helpFoe))
                        && helpFriend.Body != null && helpFriend.Body.Alive
                        && helpFoe.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= HelpRange + 4)
                    {
                        foe = helpFoe;
                        friend = helpFriend;
                    }
                    helpFoe = null;
                }
                if (foe == null)
                {
                    foreach (long id in new List<long>(foeHit.Keys)) if (Seconds - foeHit[id] > 60) { foeHit.Remove(id); foes.Remove(id); }
                    return false;
                }
                if (foe is EntityPlayer && friend != null && WaryRules.On)
                {
                    // (a wary village: a neighbour comes against a player only if it is no friend of his — Wary.cs)
                    if (!WaryJoins(foe)) return false;
                    StartHostile(foe, "help", friend);
                    return true;
                }
                StartFight(foe, friend);
            }
            if (Seconds < fight.Wait) return true;
            BotJob paused = job;
            job = null;                 // the walks of the fight are not the paused work's progress
            try
            {
                bool more;
                try { more = fight.Steps.MoveNext(); }
                finally { if (job == null) job = paused; }
                if (!more) EndFight();
                else
                {
                    object y = fight.Steps.Current;
                    if (y is double) fight.Wait = Seconds + (double)y;
                    else if (y is float) fight.Wait = Seconds + (float)y;
                    else if (y is int) fight.Wait = Seconds + (int)y;
                }
            }
            catch (TaskFail f)
            {
                if (fight.Result == null) fight.Result = f.Message;
                EndFight();
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] fight crashed: " + e);
                if (fight.Result == null) fight.Result = "error: " + e.Message;
                EndFight();
            }
            return true;
        }

        /// <summary>The nearest creature that struck the body within the last few seconds and may be fought, or null.</summary>
        Entity FreshFoe()
        {
            Entity foe = null;
            double best = double.MaxValue;
            foreach (var kv in foeHit)
            {
                Entity e;
                if (Seconds - kv.Value > FoeFresh || !foes.TryGetValue(kv.Key, out e) || !Foe(e)) continue;
                // The hunt's own prey is the hunt's to strike (it strikes back as hunted game does).
                if (job != null && job.Verb == "hunt" && e.EntityId == huntPreyId) continue;
                double d = e.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                if (d < best) { best = d; foe = e; }
            }
            return foe;
        }

        double nextChargeLook, nextFarChargeLook;

        /// <summary>
        /// A creature running at the body to strike it (its mind's seek or attack aimed at this bot, within 10 m, four looks
        /// a second), or a shooter aiming from up to 30 m in plain sight (one look a second): seen, as a player sees a wolf
        /// come at him, and met with the first blow instead of waiting for its bite. The game's
        /// creatures aim at a bot only after it struck them or theirs (retaliateAttacks); none of it with no player near.
        /// </summary>
        Entity ChargingFoe()
        {
            nextChargeLook = Seconds + 0.25;
            bool far = Seconds >= nextFarChargeLook;
            if (far) nextFarChargeLook = Seconds + 1;
            Entity found = null;
            double best = double.MaxValue;
            foreach (Entity e in sapi.World.GetEntitiesAround(bot.ServerPos.XYZ, far ? 30 : 10, 8, en => en is EntityAgent && en.Alive && !(en is EntityPlayer) && !(en is EntityPlayerBot)))
            {
                if (!Foe(e) || (job != null && job.Verb == "hunt" && e.EntityId == huntPreyId)) continue;
                if (!AimsAt(e, bot)) continue;
                if (ShyOf(e)) continue;     // a shooter just got away from, only aiming: no new fight (CombatSafety.cs NoteShy)
                double d = e.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                int rays = 0;
                // (from afar only a shooter: whatever runs is met at 10 m, as before)
                if (d > 10 && (!RangedOpponent(e) || !EntitySeen(EyeAt(bot.ServerPos.XYZ), e, ref rays))) continue;
                if (d < best) { best = d; found = e; }
            }
            return found;
        }

        /// <summary>Whether the creature's mind now seeks or strikes this body (not flees from it).</summary>
        static bool AimsAt(Entity e, Entity body)
        {
            IAiTask[] active = e.GetBehavior<EntityBehaviorTaskAI>()?.TaskManager?.ActiveTasksBySlot;
            if (active == null || body == null) return false;
            foreach (IAiTask t in active)
                // Fleeing from the body or looking at it (a trader's lookatentity) is no going for it.
                if (t is AiTaskBaseTargetable tt && !(t is AiTaskFleeEntity) && !(t is AiTaskLookAtEntity) && tt.TargetEntity == body) return true;
            return false;
        }

        /// <summary>
        /// The beast that struck the body within the last few seconds and is stronger than it (Beasts.cs Outmatches) — one that
        /// keeps to its ground (runs at whoever comes within 12 m at most, or strikes only back: sheep, boars, deer, goats), or
        /// one in the same pen as the body; null when none. Predators that hunt a player down (wolves 15 m, drifters, a moose)
        /// are fought as before: one does not outrun them. The hunt's own prey is the hunt's (it steps off by itself).
        /// </summary>
        Entity StrongerBeast()
        {
            if (beastHit.Count == 0) return null;
            Entity found = null;
            foreach (var kv in beastHit)
            {
                Entity e;
                if (Seconds - kv.Value > FoeFresh || !beastsHit.TryGetValue(kv.Key, out e) || e == null || !e.Alive) continue;
                if (job != null && job.Verb == "hunt" && e.EntityId == huntPreyId) continue;
                if (ShouldRetreat(e)) { found = e; break; }
            }
            if (found == null)
                foreach (long id in new List<long>(beastHit.Keys)) if (Seconds - beastHit[id] > 60) { beastHit.Remove(id); beastsHit.Remove(id); }
            return found;
        }

        /// <summary>A creature that runs a striker down far (a wolf 15 m, a bear, a drifter): stepping off from it does not
        /// end the fight (Beasts.cs ChargeRange; ShouldRetreat's ≤ 12 m ones keep to their ground).</summary>
        bool Pursues(Entity e) => e != null && e.Alive && (ChargeRange(e) > 12 || !IsAnimal(e));

        bool ShouldRetreat(Entity e)
        {
            if (e == null || !IsAnimal(e) || !Outmatches(e)) return false;
            if (ChargeRange(e) <= 12) return true;
            Ground g = PenAt(FeetCell(bot.ServerPos.XYZ));
            return g != null && InGround(g, e);
        }

        /// <summary>A fight begins: struck or charged (self-defence), a neighbour's call, the mind's order (attack), a hunt of
        /// game that fights back (hunt=true, ordered too) — all fought by FightSteps.</summary>
        Fight StartFight(Entity foe, ClaudeBotSystem friend, bool charged = false, bool retreat = false, bool ordered = false, bool hunt = false,
            bool playerFlight = false, string weapon = null, string hostile = null)
        {
            bot.wppathTraverser.Stop();
            if (hunt) ordered = true;
            var f = new Fight
            {
                Foe = foe, Body = bot, FoeCode = foe is EntityPlayer ? PlayerNameOf(foe) : foe.Code.Path, Friend = friend, Helping = friend?.Def?.Name, Start = Seconds,
                HpStart = (float)Math.Round(HealthNow(), 1), HandWas = bot.RightHandItemSlot?.Itemstack, Retreat = retreat, Ordered = ordered,
                Hunt = hunt, Player = foe is EntityPlayer, Hostile = hostile
            };
            fight = f;
            f.Anchor = AnchorFor(f);
            f.Judge = NewJudge();
            if (playerFlight)
            {
                // A player struck on purpose: away from him first, towards the village (PlayerDefense.cs); the
                // neighbours are called (a clear attack only ever gets here).
                f.Steps = PlayerFlightSteps(f).GetEnumerator();
                JObject pe = Ev("fight");
                pe["state"] = "start";
                pe["by"] = f.FoeCode;
                pe["byId"] = foe.EntityId;
                pe["player"] = true;
                pe["flee"] = true;
                pe["d"] = Math.Round(foe.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1);
                AddHp(pe);
                pe["msg"] = f.FoeCode + " (a player) struck me on purpose: I run from him towards the village and the neighbours, and fight back if he runs me down"
                    + (job != null ? "; my work " + job.Verb + " " + job.Id + " waits" : "");
                Emit(pe);
                if (mgr != null)
                    foreach (ClaudeBotSystem b in mgr.Bots)
                        if (b != this) try { b.HelpAsked(foe, this); } catch (Exception ex) { Log("help: " + ex.Message); }
                return f;
            }
            if (retreat)
            {
                NoteDanger(foe, "struck");
                beastHit.Remove(foe.EntityId);
                foeHit.Remove(foe.EntityId);
                f.Steps = RetreatSteps(f).GetEnumerator();
                JObject r = Ev("fight");
                r["state"] = "start";
                r["retreat"] = true;
                r["by"] = f.FoeCode;
                r["byId"] = foe.EntityId;
                r["d"] = Math.Round(foe.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1);
                r["blow"] = Math.Round(BlowOf(foe), 1);
                r["chase"] = Math.Round(TemperOf(foe)?.Angry ?? 0);
                if (charged) r["charged"] = true;
                AddHp(r);
                r["msg"] = f.FoeCode + (charged ? " runs at me" : " struck me") + " and is stronger than I am (" + N(BlowOf(foe)) + " a blow, I have "
                    + N(HealthNow()) + "): I step out of its reach instead of fighting" + (job != null ? "; my work " + job.Verb + " " + job.Id + " stops here" : "");
                Emit(r);
                return f;
            }
            f.Volley = VolleyOf(weapon);
            f.With = weapon != null ? ArmWith(weapon) : ordered ? ArmForChosenFight() : TakeBestWeapon();
            f.Steps = FightSteps(f).GetEnumerator();
            JObject e = Ev("fight");
            e["state"] = "start";
            e["by"] = f.FoeCode;
            e["byId"] = foe.EntityId;
            e["d"] = Math.Round(foe.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1);
            e["with"] = f.With ?? "hands";
            if (f.Helping != null) e["helping"] = f.Helping;
            if (charged) e["charged"] = true;
            AddHp(e);
            if (hunt) e["hunt"] = true;
            else if (ordered) e["ordered"] = true;
            if (f.Hostile != null) e["hostile"] = f.Hostile;
            e["msg"] = (f.Hostile != null ? HostileMsg(f)
                    : f.Helping != null ? f.FoeCode + " set on " + f.Helping + " near me: I went to strike it"
                    : hunt ? "hunting " + f.FoeCode + ", it fights back: I fight it"
                    : ordered ? "I went to strike " + f.FoeCode
                    : charged ? f.FoeCode + " ran at me: I turned on it" : f.FoeCode + " struck me: I turned on it")
                + " with " + (f.With ?? "my bare hands") + (!ordered && job != null ? "; my work " + job.Verb + " " + job.Id + " waits" : "");
            Emit(e);
            // Neighbours near come and strike it too, as players come to one who shouts.
            if (!ordered && f.Helping == null && mgr != null)
                foreach (ClaudeBotSystem b in mgr.Bots)
                    if (b != this) try { b.HelpAsked(foe, this); } catch (Exception ex) { Log("help: " + ex.Message); }
            return f;
        }

        /// <summary>The body died with a fight on (Body.cs OnEntityDeath): that fight ends so.</summary>
        void FightDied()
        {
            foeHit.Clear();
            beastHit.Clear();
            helpFoe = null;
            if (fight == null) return;
            if (fight.Picking) { fight = null; return; }
            fight.Result = "died";
            EndFight();
        }

        bool fightLog;
        double fightLogChecked = -999;

        /// <summary>Each step of a fight into the server log, where claudebot-debug.txt is (the stand).</summary>
        void FightLog(string s)
        {
            if (Seconds - fightLogChecked > 30)
            {
                fightLogChecked = Seconds;
                fightLog = File.Exists(Path.Combine(GamePaths.DataPath, "claudebot-debug.txt"));
            }
            if (fightLog) Log("fight " + Math.Round(Seconds, 1) + ": " + s);
        }

        internal void Helps(string name)
        {
            if (fight != null && !fight.Helpers.Contains(name)) fight.Helpers.Add(name);
        }

        float HealthNow()
        {
            var h = bot.WatchedAttributes.GetTreeAttribute("health");
            return h == null ? 0 : h.GetFloat("currenthealth");
        }

        void AddHp(JObject e)
        {
            var h = bot.WatchedAttributes.GetTreeAttribute("health");
            if (h == null) return;
            e["hp"] = Math.Round(h.GetFloat("currenthealth"), 1);
            e["hpMax"] = Math.Round(h.GetFloat("maxhealth"), 1);
        }

        /// <summary>The best weapon for a blow into the right hand (by the game's attack power and the weapon's reach; a bow or
        /// a sling is no club); its code, or null when nothing beats the bare hand (then the hand keeps what it holds).
        /// Reach counts: the body steps out of the foe's swing while winding up (CombatStep), and a blow lands only if the
        /// foe is still within the weapon's reach when it falls. A tool of the default reach (1.5: a pickaxe, a shovel, the
        /// bare hand) loses a quarter of its power by that; an axe or a club (2) and a spear (3.5) none. 23.11 «Проба» live
        /// check: Лука took a drifter on with his iron pickaxe (power 2.25) over the flint spear in his bag (2.0) — 2 blows
        /// of 11 landed, 11.9 hp lost; the spear's bearer landed 7/7, 16/16.</summary>
        string TakeBestWeapon()
        {
            System.Func<ItemStack, float> power = st =>
            {
                if (st == null || st.Collectible == null) return 0;
                string k = RangedKind(st);
                if (k == "bow" || k == "sling" || PlayerOnlyInHand(st)) return 0;
                float p, r = GlobalConstants.DefaultAttackRange;
                try { p = st.Collectible.GetAttackPower(st); } catch (Exception) { return 0; }
                try { r = st.Collectible.GetAttackRange(st); } catch (Exception) { }
                return p * (float)Math.Min(1.0, r / 2.0);
            };
            ItemStack held = bot.RightHandItemSlot?.Itemstack;
            ItemStack best = null;
            float bare = 0.5f * (float)Math.Min(1.0, GlobalConstants.DefaultAttackRange / 2.0);
            float top = Math.Max(bare, power(held));
            if (power(held) > bare) best = held;
            for (int i = 0; i < bag.Count; i++)
            {
                if (bag[i].Empty) continue;
                float p = power(bag[i].Itemstack);
                if (p > top) { top = p; best = bag[i].Itemstack; }
            }
            if (best == null) return null;
            if (best != held) { ItemStack want = best; Equip(st => st == want); }
            return CodeOf(bot.RightHandItemSlot?.Itemstack);
        }

        /// <summary>How near the foe must be for a blow with what is in the hand (centre to centre: the item's reach and the
        /// bodies' half widths).</summary>
        double BlowReach()
        {
            ItemStack st = bot.RightHandItemSlot?.Itemstack;
            float r = GlobalConstants.DefaultAttackRange;
            if (st != null) try { r = st.Collectible.GetAttackRange(st); } catch (Exception) { }
            return Math.Max(2.2, Math.Min(3.6, r + 0.7));
        }

        /// <summary>The foe still at it: a blow from it lately (to this body or, helping, to the friend's).</summary>
        bool Pressing(Fight f, double within)
        {
            if (Seconds - FoeLastHit(f.Foe.EntityId) < within || AimsAt(f.Foe, bot)) return true;
            if (f.Friend != null && AimsAt(f.Foe, f.Friend.Body)) return true;
            return f.Friend != null && f.Friend.Body != null && f.Friend.Body.Alive && Seconds - f.Friend.FoeLastHit(f.Foe.EntityId) < within;
        }

        /// <summary>Its foe has let it be, yet goes for it or a neighbour still (a shooter between shots): not gone.</summary>
        bool StillAtUs(Fight f)
        {
            if (!Grouped(f)) return false;
            foreach (Threat t in Field(f))
                if (t.Foe == f.Foe) return (t.AtMe || t.AtMate != null) && t.Foe.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= FieldShooterRange;
            return false;
        }

        IEnumerable<object> FightSteps(Fight f)
        {
            Entity foe = f.Foe;
            if (f.Friend != null) f.Friend.Helps(def.Name);
            if (!f.Player) FightLog(f.FoeCode + ": danger " + Math.Round(FoeDanger(f), 1) + " a blow or shot");
            while (true)
            {
                if (f.Foe.Alive)
                {
                    Retarget(f);
                    CallMates(f);
                }
                foe = f.Foe;
                if (!foe.Alive)
                {
                    f.Result = foe.DespawnReason != null && foe.DespawnReason.Reason != EnumDespawnReason.Death ? "gone" : "killed";
                    yield break;
                }
                if (!foe.IsInteractable || foe.ServerPos.Dimension != bot.ServerPos.Dimension) { f.Result = "gone"; yield break; }
                // A player in creative or spectator mode takes no harm by the game's own rules: no fight to go on with.
                if (f.Player && !SurvivalPlayer(foe)) { f.Result = "unhurtable"; yield break; }
                if (Seconds - f.Start > FightLongest) { f.Result = "long"; yield break; }
                double d = foe.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                // A player being driven off (Wary.cs): over when he is far off, at the spawn, after FightMax, or the body hurt.
                if (f.Hostile != null)
                {
                    string end = HostileEnd(f, foe, d);
                    if (end != null) { f.Result = end; yield break; }
                }
                // Gone off: no blow from it for a while and out of reach (fled, or lost interest).
                else if (!f.Ordered && !Pressing(f, 8) && d > 5 && Seconds - f.Start > 3 && !StillAtUs(f))
                {
                    if (LeaveForAnother(f)) { yield return null; continue; }
                    f.Result = "gone";
                    yield break;
                }
                if (d > (f.Volley != null ? VolleyChase : HelpRange + 8))
                {
                    if (LeaveForAnother(f)) { yield return null; continue; }
                    f.Result = "gone";
                    yield break;
                }
                // A hunt's prey that has struck the hunter hard: the hunt leaves it (Hunting.cs steps off and says why).
                // (Not one that hunts the body down — a wolf, a bear: one does not outrun it, stepping off only bares the back.)
                if (f.Hunt && !Pursues(foe) && (PreyTooHard(foe) || HealthShare() < 0.3f)) { f.Result = "too hard"; yield break; }
                // No longer safe to press it (CombatSafety.cs): from here on only away from it, blows while it is on the body.
                string notSafe = UnsafeToGoOn(f, d);
                if (notSafe != null)
                {
                    f.Unsafe = notSafe;
                    f.UnsafeAt = Seconds;
                    f.TerrainRoute = null;
                    FightLog("unsafe: " + notSafe);
                    foreach (object step in DisengageSteps(f)) yield return step;
                    yield break;
                }
                // A chosen bow, sling or throw: loosed while it is off, backing as it comes; else the sidearm's blows.
                string volley = f.TerrainRoute == null ? VolleyNow(f, d) : null;
                if (volley != null)
                {
                    var shot = new Shot();
                    f.ShotKind = volley;
                    try
                    {
                        foreach (object s in Loose(volley, foe, null, shot, f)) yield return s;
                    }
                    finally
                    {
                        StopBackingOff();
                    }
                    if (shot.Loosed)
                    {
                        f.Shots.Shots.Add(shot);
                        f.Blows++;
                        f.WalkFails = 0;
                        if (shot.Hit)
                        {
                            f.Hits++;
                            f.ApproachBest = double.MaxValue;       // (a shooter answered from afar is no stall)
                        }
                        yield return null;
                        continue;
                    }
                    d = foe.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                }
                TakeSidearm(f, d);
                double reach = BlowReach();
                bool wolf = IsAdultWolf(foe);
                if (BelowBattleLedge(foe))
                {
                    if (RangedOpponent(foe) && (AimsAt(foe, bot) || Pressing(f, 8)))
                    {
                        // One that shoots up: the fight ended here as "gone" left the body on the edge under its shots.
                        f.Unsafe = "it shoots from below a drop I would not go down";
                        f.UnsafeAt = Seconds;
                        f.TerrainRoute = null;
                        FightLog("unsafe: " + f.Unsafe);
                        foreach (object step in DisengageSteps(f)) yield return step;
                        yield break;
                    }
                    FightLog("left " + f.FoeCode + " below a drop");
                    if (LeaveForAnother(f)) { yield return null; continue; }
                    f.Result = "gone";
                    yield break;
                }
                // The legs keep working through the swing and the recovery: a route out of a tight place first, then a
                // round up close (out of its swing, the lunge, a step back).
                if (f.TerrainRoute != null)
                {
                    foreach (object step in CombatStep(f, 0.25, wolf: wolf, routeOnly: true)) yield return step;
                    continue;
                }
                if ((!f.Player || d <= reach + 0.8) && (BlowTarget(foe, FightSlack()) != null || SwingingAtBody(foe)))
                {
                    f.SpotSteps = 0;
                    foreach (object step in MeleeRound(f, wolf)) yield return step;
                    continue;
                }
                f.TerrainRoute = null;
                // Another one upon it and no blow of its own: out of that one's reach first, then the choice again.
                if (OtherPresses(f))
                {
                    Vec3d was = bot.ServerPos.XYZ;
                    foreach (object step in CombatStep(f, 0.2, wolf: wolf)) yield return step;
                    f.SwitchAt = Math.Min(f.SwitchAt, Seconds);
                    if (HorizDist(was, bot.ServerPos.XYZ) > 0.05)
                    {
                        yield return null;
                        continue;
                    }
                    yield return null;          // (cornered: on to whatever blow or step there is)
                }
                // A shooter keeps its distance (stay-in-range): closed on at the sprint right up to the blow, the
                // last metres too — at a walk it backs off as fast as one comes (s1 bowtorn: 4 m off for 20 s).
                if (!f.Player && RangedOpponent(foe))
                {
                    Vec3d startedAt = bot.ServerPos.XYZ;
                    foreach (object step in RangedAdvance(f)) yield return step;
                    if (f.TerrainRoute != null || HorizDist(startedAt, bot.ServerPos.XYZ) > 0.12 ||
                        Seconds < f.CoverHoldUntil || Seconds < f.ProjectileDodgeUntil)
                    {
                        // A knockback or newly blocked lane can end RangedAdvance before its first yield.
                        // Never spin inside one server tick waiting for an in-game deadline to expire.
                        yield return null;
                        continue;
                    }
                }
                FightLog(f.FoeCode + " at " + Math.Round(d, 1) + " m, reach " + Math.Round(reach, 1) + ", its last blow " + Math.Round(Seconds - FoeLastHit(foe.EntityId), 1) + " s ago");
                // At range: a bow or a sling loosed at it (a spear thrown only with another weapon left for the blows).
                if (!f.Ordered && !f.Player && d > Math.Max(4, reach + 1))     // (no shots at a player: blows only)
                {
                    string kind = RangedReady(null);
                    if (kind == "spear" && CountCarried(st => RangedKind(st) == "spear") < 2) kind = null;
                    if (kind != null && AimNow(kind, foe).WhyNot == null)
                    {
                        var shot = new Shot();
                        f.ShotKind = kind;
                        foreach (object s in Loose(kind, foe, null, shot)) yield return s;
                        f.Shots.Shots.Add(shot);
                        if (shot.Loosed)
                        {
                            f.Blows++;
                            if (shot.Hit) f.Hits++;
                            TakeBestWeapon();
                            continue;
                        }
                    }
                }
                // Not in reach (or a wall between): up to it, until a blow would land.
                if (wolf)
                {
                    f.WolfJumpHeading = null;
                    f.WolfJumpDodged = false;
                }
                if (f.WalkFails >= 3)
                {
                    if (LeaveForAnother(f)) { yield return null; continue; }
                    if (f.Ordered || !Pressing(f, 8)) { f.Result = "unreachable"; yield break; }
                    FaceTowards(foe.ServerPos.XYZ);
                    yield return 0.5;
                    continue;
                }
                // Near and yet no blow (a wall's corner between): a step to where one lands, as a player leans out round
                // the corner. The walk cannot: it counts "near + 0.25, within two cells" as there and stands.
                if (!f.Player && d <= reach + SpotLook && f.SpotSteps < SpotTries && bot.OnGround && !bot.FeetInLiquid)
                {
                    Vec3d spot = BlowSpot(foe, bot.ServerPos.XYZ);
                    if (spot != null)
                    {
                        f.SpotSteps++;
                        f.WalkFails = 0;
                        FightLog("step to a clear blow: " + P(spot));
                        foreach (object step in StepToBlowSpot(f, spot)) yield return step;
                        yield return null;
                        continue;
                    }
                }
                string fail = null;
                Vec3d walkTarget = foe.ServerPos.XYZ;
                Vec3d walkStart = bot.ServerPos.XYZ;
                double replanAt = Seconds + 0.4;
                double near = MeleeApproachDistance(foe);
                // Near enough, no blow and no spot for one by a straight step (BlowSpot): the way round the obstacle, up
                // close; left as soon as a blow would land or it swings.
                if (HorizDist(walkStart, walkTarget) <= near + 1.0) near = 1.0;
                bool walked = false;
                using (IEnumerator<object> walk = WalkTo(walkTarget, near, 6).GetEnumerator())
                {
                    while (true)
                    {
                        try { if (!walk.MoveNext()) break; }
                        catch (TaskFail tf) { fail = tf.Message; break; }
                        walked = true;
                        yield return walk.Current;
                        if (f.Volley != null && Seconds >= replanAt
                            && VolleyNow(f, foe.ServerPos.DistanceTo(bot.ServerPos.XYZ)) != null) break;
                        if (!foe.Alive || BelowBattleLedge(foe) || BlowTarget(foe, FightSlack()) != null
                            || !f.Player && SwingingAtBody(foe) || OtherPresses(f)) break;
                        // Re-enter tactical steering as soon as a shot becomes visible around the obstacle.
                        // The ordinary path remains useful while the wall still screens the body.
                        if (!f.Player && bot.OnGround && !bot.FeetInLiquid && RangedOpponent(foe) &&
                            (IncomingShotDodge(f) != null || (Seconds >= replanAt && RangedApproachLane(f) != null))) break;
                        if (Seconds >= replanAt && HorizDist(walkTarget, foe.ServerPos.XYZ) > 0.8) break;
                    }
                }
                FightLog("walked up: now " + Math.Round(foe.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1) + " m" + (fail != null ? ", " + fail : ""));
                if (!walked) yield return null;        // (a failed try is one per tick, not three in one)
                double remaining = foe.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                if (foe.Alive)
                {
                    if (BlowTarget(foe, FightSlack()) != null || remaining < d - 0.5 ||
                        (fail == null && HorizDist(walkStart, bot.ServerPos.XYZ) > 0.5)) f.WalkFails = 0;
                    else f.WalkFails++;
                }
            }
        }

        /// <summary>
        /// A blow of the body's weapon. EntityBehaviorRipHarvestable (drifter, shiver, bowtorn) reads the striker's hand and,
        /// for a "ripHarvest" weapon (every falx), one blow in four asks the striker for its Player: a resident has none and
        /// the game threw inside ReceiveDamage, the fight broke off. The weapon is out of that behaviour's sight for the
        /// call; what it rips is given to a player alone anyway.
        /// </summary>
        void StrikeBlow(Entity foe, ItemSlot hand, DamageSource source, float power)
        {
            ItemStack held = hand?.Itemstack;
            if (held?.ItemAttributes?.IsTrue("ripHarvest") != true || foe.GetBehavior("ripharvestable") == null)
            {
                foe.ReceiveDamage(source, power);
                return;
            }
            hand.Itemstack = null;
            try { foe.ReceiveDamage(source, power); }
            finally { if (hand.Itemstack == null) hand.Itemstack = held; }
        }

        void LandFightBlow(Fight f, ItemSlot hand, ItemStack weapon, EnumTool? tool, float power)
        {
            Entity foe = f.Foe;
            float before = HealthOf(foe);
            StrikeBlow(foe, hand, new DamageSource
            {
                Source = EnumDamageSource.Entity,
                SourceEntity = bot,
                CauseEntity = bot,
                Type = tool == EnumTool.Spear || tool == EnumTool.Knife || tool == EnumTool.Sword ? EnumDamageType.PiercingAttack
                    : tool == EnumTool.Axe ? EnumDamageType.SlashingAttack : EnumDamageType.BluntAttack,
                DamageTier = weapon == null ? 0 : weapon.Collectible.ToolTier
            }, power);
            float dealt = Math.Max(0, before - HealthOf(foe));
            if (dealt > 0) f.Hits++;
            f.Dealt += dealt;
            if (weapon != null && weapon.Collectible.Tool != null)
            {
                weapon.Collectible.DamageItem(sapi.World, bot, hand, 1);
                hand.MarkDirty();
            }
        }

        /// <summary>Where to step to out of the beast's reach: out of the pen through its gate when both are in one, else
        /// straight away from it (or aslant, when straight away is no way).</summary>
        List<Vec3d> RetreatPoints(Entity beast, double keep)
        {
            var pts = new List<Vec3d>();
            Vec3d me = bot.ServerPos.XYZ, it = beast.ServerPos.XYZ;
            Ground g = PenAt(FeetCell(me));
            if (g != null && InGround(g, beast))
            {
                List<BlockPos> gates = GatesOf(g);
                gates.Sort((a, b) => Center(a).DistanceTo(me).CompareTo(Center(b).DistanceTo(me)));
                foreach (BlockPos gate in gates)
                {
                    BlockPos inside, outside;
                    if (!GateSides(gate, g, out inside, out outside)) continue;
                    double ox = outside.X - inside.X, oz = outside.Z - inside.Z;
                    pts.Add(new Vec3d(outside.X + 0.5 + ox * 3, outside.Y, outside.Z + 0.5 + oz * 3));
                    pts.Add(Center(outside));
                }
            }
            double dx = me.X - it.X, dz = me.Z - it.Z, len = Math.Sqrt(dx * dx + dz * dz);
            if (len < 0.1) { dx = 1; dz = 0; len = 1; }
            dx /= len;
            dz /= len;
            foreach (double a in new[] { 0.0, 0.6, -0.6, 1.2, -1.2 })
            {
                double cx = dx * Math.Cos(a) - dz * Math.Sin(a), cz = dx * Math.Sin(a) + dz * Math.Cos(a);
                pts.Add(new Vec3d(it.X + cx * (keep + 2), me.Y, it.Z + cz * (keep + 2)));
            }
            return pts;
        }

        /// <summary>
        /// Out of the reach of a beast stronger than the body, as a player backs off from a ram: away (out of its pen through
        /// the gate, shut behind) till it is farther than it runs at one (more while it is angry) and no longer after the body;
        /// cornered (no way off within 40 s, it still striking) — then it is fought after all, the best weapon in hand.
        /// </summary>
        IEnumerable<object> RetreatSteps(Fight f)
        {
            Entity beast = f.Foe;
            Temper t = TemperOf(beast);
            // Angry, it chases the one that struck it (20 m for sheep, 30 s): farther then; calm — a few steps off.
            double keep = Math.Min(24, Math.Max(8, (Angry(beast) ? t?.Angry ?? 0 : 0) + 3));
            int tries = 0;
            foreach (Vec3d to in RetreatPoints(beast, keep))
            {
                if (!beast.Alive) { f.Result = "killed"; yield break; }
                double d = beast.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                if (d >= keep && !AimsAt(beast, bot)) { f.Result = "retreated"; yield break; }
                if (Seconds - f.Start > 40 || ++tries > 5) break;
                IEnumerator<object> walk = WalkTo(to, 1.6, 15).GetEnumerator();
                while (true)
                {
                    try { if (!walk.MoveNext()) break; }
                    catch (TaskFail) { break; }
                    yield return walk.Current;
                    if (beast.ServerPos.DistanceTo(bot.ServerPos.XYZ) >= keep && !AimsAt(beast, bot)) break;
                }
                walk.Dispose();
                FightLog("retreat from " + f.FoeCode + ": now " + Math.Round(beast.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1) + " m, keep " + keep);
            }
            if (!beast.Alive) { f.Result = "killed"; yield break; }
            if (beast.ServerPos.DistanceTo(bot.ServerPos.XYZ) >= keep || !Pressing(f, 4)) { f.Result = "retreated"; yield break; }
            // Cornered: fought after all.
            f.Retreat = false;
            f.With = TakeBestWeapon();
            Emit(Ev("bot", "msg", "could not get out of the reach of " + f.FoeCode + ": I fight it with " + (f.With ?? "my bare hands")));
            foreach (object s in FightSteps(f)) yield return s;
        }

        void EndFight(bool pickShots = true)
        {
            Fight f = fight;
            fight = null;
            if (f == null) return;
            if (f.Retreat)
            {
                EndRetreat(f);
                return;
            }
            try { f.Steps.Dispose(); } catch { }
            if (bot != null)
            {
                bot.wppathTraverser.Stop();
                StopWalkAnim();
            }
            if (f.Picking) return;
            if (bot != null)
            {
                // What was in the hand back into it (the work's tool).
                ItemStack was = f.HandWas;
                if (was != null && bot.RightHandItemSlot?.Itemstack != was && BagFind(st => st == was) >= 0) Equip(st => st == was);
            }
            lastFightEnd = Seconds;
            if (f.Ordered) finishFightOrder = true;
            if (f.Player && attacker == f.Foe) attacker = null;     // (a fresh deliberate blow starts the reflex again, not the old one)
            foeHit.Remove(f.Foe.EntityId);
            string res = f.Result ?? "gone";
            string word = res == "killed" ? "killed it" : res == "died" ? "it killed me" : res == "gone" ? "it went off" : res == "unreachable" ? "I could not get to it"
                : res == "long" ? (f.Unsafe != null ? "I could not get away, it is still after me" : "it is still about after 3 minutes of it")
                : res == "too hard" ? "it struck me too hard, I left it"
                : res == "fled" ? "I got away from him" : res == "unhurtable" ? "he is in creative or spectator mode and cannot be hurt"
                : res == "retreated" ? "I got away from it" : res;
            if (f.Unsafe != null) word = "stopped pressing it, " + f.Unsafe + " — " + word;
            JObject e = Ev("fight");
            e["state"] = "end";
            e["by"] = f.FoeCode;
            e["byId"] = f.Foe.EntityId;
            e["result"] = res == "killed" || res == "died" || res == "gone" || res == "unreachable" || res == "long" || res == "stopped" || res == "too hard"
                || res == "fled" || res == "unhurtable" || res == "retreated" ? res : "broke";
            if (f.Unsafe != null) e["unsafe"] = f.Unsafe;
            if (f.HitsTaken > 0) e["hitsTaken"] = f.HitsTaken;
            if (f.Player) e["player"] = true;
            if (f.Hostile != null)
            {
                e["hostile"] = f.Hostile;
                HostileOver(f, res);
            }
            e["secs"] = Math.Round(Seconds - f.Start);
            e["blows"] = f.Blows;
            e["hits"] = f.Hits;
            e["dealt"] = Math.Round(f.Dealt, 1);
            if (f.Misses > 0) e["misses"] = f.Misses;
            if (f.Hunt) e["hunt"] = true;
            else if (f.Ordered) e["ordered"] = true;
            if (f.Backsteps > 0) e["backsteps"] = f.Backsteps;
            if (f.WolfManeuvers > 0) e["wolfManeuvers"] = f.WolfManeuvers;
            if (f.WolfJumpDodges > 0) e["wolfJumpDodges"] = f.WolfJumpDodges;
            if (f.TerrainRoutes > 0) e["terrainRoutes"] = f.TerrainRoutes;
            if (f.TerrainWaypoints > 0) e["terrainWaypoints"] = f.TerrainWaypoints;
            if (f.ProjectileDodges > 0) e["projectileDodges"] = f.ProjectileDodges;
            if (f.CoverMoves > 0) e["coverMoves"] = f.CoverMoves;
            if (f.Most > 1) e["group"] = f.Most;
            if (f.Switches > 0) e["switches"] = f.Switches;
            if (f.GroupSteps > 0) e["groupSteps"] = f.GroupSteps;
            if (bot != null) e["took"] = Math.Round(Math.Max(0, f.HpStart - HealthNow()), 1);
            if (f.Helping != null) e["helping"] = f.Helping;
            if (f.Helpers.Count > 0) e["helpers"] = new JArray(f.Helpers.ToArray());
            if (res == "killed" && !f.Foe.Alive && f.Foe.GetBehavior<EntityBehaviorHarvestable>() != null)
            {
                e["carcass"] = f.Foe.EntityId;
                e["pos"] = new JArray(Math.Round(f.Foe.ServerPos.X), Math.Round(f.Foe.ServerPos.Y), Math.Round(f.Foe.ServerPos.Z));
            }
            if (bot != null) AddHp(e);
            string shots = f.Shots.Shots.Count == 0 ? "" : "; " + ShotsText(f.Shots, f.ShotKind);
            e["msg"] = (f.Helping != null ? "helped " + f.Helping + " against " : "fought ") + f.FoeCode + ": " + word + " ("
                + f.Hits + " blows landed of " + f.Blows + ", " + (int)Math.Round(Seconds - f.Start) + " s"
                + (f.Most > 1 ? "; " + f.Most + " of them at me at once" : "")
                + (f.Helpers.Count > 0 ? "; " + string.Join(", ", f.Helpers.ToArray()) + " came and struck it too" : "") + ")"
                + (e["carcass"] != null && !f.Hunt ? "; its carcass #" + f.Foe.EntityId + " lies at " + P(f.Foe.ServerPos.XYZ) + " (hunt animal=" + f.Foe.EntityId + " butchers it)" : "")
                + shots;
            lastFight = new JObject { ["by"] = f.FoeCode, ["result"] = (string)e["result"], ["t"] = Math.Round(Now()) };
            if (f.Helping != null) lastFight["helping"] = f.Helping;
            if (f.Unsafe != null) lastFight["unsafe"] = f.Unsafe;       // («Сейчас»: a "long" of it is a getaway that failed)
            if (f.Helpers.Count > 0) lastFight["helpers"] = new JArray(f.Helpers.ToArray());
            if (e["carcass"] != null) lastFight["carcass"] = e["carcass"];
            Emit(e);
            // What was loosed at it, lying about: picked up once it is over (a short job of the fight's own, the work waits).
            if (!pickShots) return;
            List<Entity> lying = LyingOf(f.Shots);
            if (lying.Count > 0 && bot != null)
            {
                fight = new Fight { Foe = f.Foe, Body = bot, FoeCode = f.FoeCode, Start = Seconds, Result = "picked", Picking = true };
                fight.Steps = PickShots(lying, f.Shots).GetEnumerator();
            }
        }

        /// <summary>The retreat over: told, the place in the village's ledger, the work that was there failed (not taken up again
        /// where the beast is — the next one at it is told why).</summary>
        void EndRetreat(Fight f)
        {
            try { f.Steps.Dispose(); } catch { }
            if (bot != null)
            {
                bot.wppathTraverser.Stop();
                StopWalkAnim();
            }
            lastFightEnd = lastRetreatEnd = Seconds;
            foeHit.Remove(f.Foe.EntityId);
            beastHit.Remove(f.Foe.EntityId);
            string res = f.Result ?? "retreated";
            if (f.Foe.Alive) NoteDanger(f.Foe, "struck");
            double r = TemperOf(f.Foe)?.Angry ?? 0;
            JObject e = Ev("fight");
            e["state"] = "end";
            e["retreat"] = true;
            e["by"] = f.FoeCode;
            e["byId"] = f.Foe.EntityId;
            e["result"] = res == "died" || res == "killed" ? res : "retreated";
            e["secs"] = Math.Round(Seconds - f.Start);
            e["blow"] = Math.Round(BlowOf(f.Foe), 1);
            e["chase"] = Math.Round(r);
            e["pos"] = new JArray(Math.Round(f.Foe.ServerPos.X), Math.Round(f.Foe.ServerPos.Y), Math.Round(f.Foe.ServerPos.Z));
            if (bot != null) e["took"] = Math.Round(Math.Max(0, f.HpStart - HealthNow()), 1);
            if (bot != null) AddHp(e);
            string keepOff = "keep off " + P(f.Foe.ServerPos.XYZ) + " for a while and do not strike it — it turns on whoever strikes it or its herd"
                + (r > 0 ? " and chases him up to " + (int)r + " m" : "");
            e["msg"] = res == "died" ? f.FoeCode + " killed me before I got out of its reach"
                : "stepped out of the reach of " + f.FoeCode + " (" + N(BlowOf(f.Foe)) + " a blow, stronger than I am): " + keepOff
                    + "; not to be fought with what I carry";
            lastFight = new JObject { ["by"] = f.FoeCode, ["result"] = (string)e["result"], ["retreat"] = true, ["t"] = Math.Round(Now()),
                ["pos"] = e["pos"] };
            Emit(e);
            if (res != "died" && job != null)
                FinishJob("failed", "left off: " + f.FoeCode + " struck me there and is stronger than I am — " + keepOff, "hazard");
        }

        /// <summary>The state's fight now (and the last one, ten minutes): for the soul's «Сейчас» (scene.py).</summary>
        void FightJson(JObject b)
        {
            if (fight != null && !fight.Picking)
            {
                var o = new JObject
                {
                    ["by"] = fight.FoeCode, ["byId"] = fight.Foe.EntityId,
                    ["d"] = Math.Round(fight.Foe.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1),
                    ["with"] = fight.With ?? "hands", ["secs"] = Math.Round(Seconds - fight.Start), ["hits"] = fight.Hits,
                    ["foeAlive"] = fight.Foe.Alive
                };
                if (fight.Helping != null) o["helping"] = fight.Helping;
                if (fight.Helpers.Count > 0) o["helpers"] = new JArray(fight.Helpers.ToArray());
                if (fight.Retreat) o["retreat"] = true;
                if (Grouped(fight) && fieldFor == fight)
                {
                    int onMe = 0;
                    foreach (Threat t in field) if (t.AtMe && t.Foe.Alive) onMe++;
                    if (onMe > 1) o["group"] = onMe;
                }
                b["fight"] = o;
            }
            if (lastFight != null && Now() - (double)lastFight["t"] < 600) b["lastFight"] = lastFight;
        }

        /// <summary>
        /// A walk (goto, come, follow) or a work taken up again after a break (dig, build, mow…) that failed soon after a
        /// fight paused it, its walk having counted the fight as standing still: once more from where the bot is now.
        /// </summary>
        bool RestartAfterFight(BotJob j, string msg)
        {
            if (lastFight == null || Seconds - lastFightEnd > 20 || j.Orig == null || j.Args?["_afterFight"] != null || msg == null) return false;
            bool resumable = Array.IndexOf(ResumableVerbs, j.Verb) >= 0;
            if (!resumable && j.Verb != "goto" && j.Verb != "come" && j.Verb != "follow") return false;
            if (!(msg.Contains("cannot get closer") || msg.Contains("took too long") || msg.Contains("stuck on the way"))) return false;
            BotJob again;
            try
            {
                var a = (JObject)j.Orig.DeepClone();
                a["_afterFight"] = true;
                if (resumable) a["resumed"] = true;
                again = new BotJob { Id = j.Id, Verb = j.Verb, Args = a, Orig = j.Orig, Steps = Skill(j.Verb, a).GetEnumerator(), Started = true };
            }
            catch (TaskFail) { return false; }
            queue.Insert(0, again);
            Emit(TaskEv(j.Id, j.Verb, "progress", "on with it after the fight with " + (string)lastFight["by"] + " (" + msg + ")"));
            return true;
        }

        /// <summary>debugbeast what=wolf [r=16] [sec=60] [provoke=true]: the nearest such creature thinks and moves for sec
        /// seconds as with a player near (Rope.cs WakeFor); provoke — struck lightly by this bot first, so it strikes back
        /// as the game's creatures do (retaliateAttacks). For the stand only (claudebot-debug.txt).</summary>
        string DebugBeast(JObject o)
        {
            NeedBot();
            string what = ((string)o["what"] ?? "wolf").ToLowerInvariant();
            int r = (int?)o["r"] ?? 16;
            Entity beast = null;
            double best = double.MaxValue;
            foreach (Entity e in sapi.World.GetEntitiesAround(bot.ServerPos.XYZ, r, r, en => en is EntityAgent && en.Alive && !(en is EntityPlayer)
                && !(en is EntityPlayerBot) && en.Code.Path.Contains(what)))
            {
                double d = e.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                if (d < best) { best = d; beast = e; }
            }
            if (beast == null) throw new TaskFail("no " + what + " within " + r + " m");
            double sec = (double?)o["sec"] ?? 60;
            WakeFor(beast, sec);
            if ((bool?)o["provoke"] ?? false)
                beast.ReceiveDamage(new DamageSource { Source = EnumDamageSource.Entity, SourceEntity = bot, CauseEntity = bot, Type = EnumDamageType.BluntAttack }, 0.1f);
            return beast.Code.Path + " #" + beast.EntityId + " at " + P(beast.ServerPos.XYZ) + " awake for " + sec + " s" + (((bool?)o["provoke"] ?? false) ? ", provoked" : "");
        }

        /// <summary>A job that failed soon after a fight paused it: said so (its walk counted the fight as standing still).</summary>
        string AfterFight(string msg)
        {
            if (lastFight == null || Seconds - lastFightEnd > 20) return msg;
            return msg + " (just after a fight with " + (string)lastFight["by"] + " paused this work)";
        }
    }
}
