using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// hunt: meat as a player of the stone age gets it (11.10, the village's winter food): a wild animal walked up to and
    /// struck with what is in the hand (a spear, a knife, an axe: the item's own attack power), then butchered with a knife
    /// — the game's harvestable drops (meat, hide, bones), as much as the animal's weight gives. Animals flee only while a
    /// player is near (their minds think only then); the bot follows a while. Never the village's own animals: none a player
    /// or a bot let out of a trap (origin "playerplaced"), none born in a pen (generation > 0 on closed ground), none in someone's claim; by
    /// default only game that does not fight back.
    ///   hunt [what=hare|chicken|deer|…] [r=48] [x= z=] [n=1]
    /// The village's own animals only named one by one — the resident's choice, as a farmer's (e426, 21.10: cull
    /// the extra mouflon rams, keep the one of the latest generation): their numbers come from `animals look=true`; into the
    /// pen the bot goes through its gate (Feeding.cs PenGateShut), with a cleaver in hand it strikes as the game's cleaver.
    ///   hunt animal=<id>[,<id>…] [for=Player]
    /// Each carcass goes to the bones as after a player (e434): butchered, emptied, a skeleton block left where it lay. A
    /// carcass already lying there (struck down earlier, or butchered and left as an empty body) is named the same way —
    /// its number from `animals look=true` — and is butchered or emptied to the bones.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly string[] PreyByDefault = { "hare", "chicken", "deer", "gazelle", "fox", "raccoon", "goat", "sheep", "moose", "elk" };
        static FieldInfo harvestDropsField;

        bool IsWildGame(Entity e, string what)
        {
            if (!IsAnimal(e) || e.GetBehavior<EntityBehaviorHarvestable>() == null) return false;
            string code = e.Code.Path;
            if (what != null) { if (!code.Contains(what)) return false; }
            else
            {
                bool prey = false;
                foreach (string p in PreyByDefault) if (code.StartsWith(p)) prey = true;
                if (!prey) return false;
            }
            if (e.Attributes.GetString("origin", null) == "playerplaced") return false;          // let out of a trap: the village's
            if (KeptBorn(e)) return false;                                                      // born of kept animals
            return WorkBlocked(e.ServerPos.AsBlockPos, null) == null;
        }

        const double WildFar = 150;                 // m from every village centre and base: a newborn of generation > 0 farther is wild
        List<double[]> settlements;
        double settlementsRead = -999;

        /// <summary>The village centres and the base's spot (village.json), read again each minute: [x, z] each.</summary>
        List<double[]> Settlements()
        {
            if (settlements != null && Seconds - settlementsRead < 60) return settlements;
            var list = new List<double[]>();
            try
            {
                string path = Path.Combine(GamePaths.DataPath, "claudebots", "village.json");
                if (File.Exists(path))
                {
                    JObject b = JObject.Parse(File.ReadAllText(path));
                    if (b["villages"] is JArray vs)
                        foreach (JToken t in vs)
                            if (t["center"] is JArray c && c.Count >= 2) list.Add(new[] { (double)c[0], (double)c[c.Count - 1] });
                    if (b["baseSpot"] is JArray bs && bs.Count >= 3) list.Add(new[] { (double)bs[0], (double)bs[2] });
                }
            }
            catch (Exception) { if (settlements != null) return settlements; }
            settlements = list;
            settlementsRead = Seconds;
            return list;
        }

        bool NearSettlement(Vec3d p)
        {
            foreach (double[] s in Settlements()) if (Math.Sqrt(Sq(p.X - s[0]) + Sq(p.Z - s[1])) < WildFar) return true;
            return false;
        }

        /// <summary>
        /// Kept (livestock), not wild. The game gives EVERY newborn generation+1, wild ones too (EntityBehaviorMultiply.GiveBirth,
        /// e495), so the generation alone tells nothing; but livestock must never be taken for game, so «wild» has to be shown:
        /// generation > 0 is kept unless the animal roams open country (not on closed ground — a pen or a yard behind its fence and
        /// gates) farther than WildFar from every village and the base. Once seen kept it is marked so for good (it may stray).
        /// </summary>
        bool KeptBorn(Entity e)
        {
            if (e.WatchedAttributes.GetInt("generation", 0) <= 0) return false;
            if (e.WatchedAttributes.GetBool("claudebotKept", false)) return true;
            if (GroundFrom(FeetCell(e.ServerPos.XYZ), PenMaxCells) == null && !NearSettlement(e.ServerPos.XYZ)) return false;
            e.WatchedAttributes.SetBool("claudebotKept", true);
            return true;
        }

        /// <summary>The animals named by number (animal=12,34 — ids from animals look=true), or null when none are named.</summary>
        static long[] ChosenAnimals(JToken t)
        {
            if (t == null) return null;
            var ids = new List<long>();
            foreach (string part in (t.Type == JTokenType.Array ? string.Join(",", t.ToObject<string[]>()) : t.ToString()).Split(',', ';', ' '))
            {
                long id;
                if (long.TryParse(part.Trim().TrimStart('#'), out id) && !ids.Contains(id)) ids.Add(id);
            }
            return ids.Count == 0 ? null : ids.ToArray();
        }

        /// <summary>A dead animal's body still lying in the world (butchered or not, not yet going to the bones): what a
        /// player would butcher or empty.</summary>
        bool IsCarcass(Entity e) => e != null && !e.Alive && e is EntityAgent ea && !ea.AllowDespawn && !(e is EntityPlayer)
            && !(e is EntityPlayerBot) && e.GetBehavior<EntityBehaviorHarvestable>() != null && DietOf(e) != null;

        /// <summary>A carcass butchered before (its drops taken out, or still in it): only to be emptied, no knife wanted.</summary>
        bool IsButcheredCarcass(Entity e) => IsCarcass(e) && e.GetBehavior<EntityBehaviorHarvestable>().IsHarvested;

        /// <summary>Skeletons (carcass-* blocks) where the game's DecayNow puts a body's: its cell or one beside.</summary>
        int SkeletonsAt(Vec3d where)
        {
            BlockPos c = where.AsBlockPos;
            int n = 0;
            foreach (BlockPos p in new[] { c, c.NorthCopy(), c.EastCopy(), c.SouthCopy(), c.WestCopy(), c.UpCopy(), c.DownCopy() })
                if (sapi.World.BlockAccessor.GetBlock(p).Code?.Path.StartsWith("carcass-") == true) n++;
            return n;
        }

        /// <summary>How long a player holds the knife on this carcass (its harvest duration by the butcher's speed); emptying
        /// a butchered one is only opening it and taking out.</summary>
        double ButcherSeconds(Entity carcass)
        {
            var h = carcass.GetBehavior<EntityBehaviorHarvestable>();
            if (h == null || h.IsHarvested) return 1.0;
            try { return Math.Max(1.5, Math.Min(10, h.GetHarvestDuration(bot.RightHandItemSlot, bot))); }
            catch (Exception) { return 2.5; }
        }

        /// <summary>Why a named animal is not to be struck now (or, dead, butchered to the bones), or null.</summary>
        string ChosenWhyNot(Entity e, long id, Vec3d around, int r, string forPlayer)
        {
            if (e == null) return "#" + id + " is not here";
            if (!e.Alive && !IsCarcass(e)) return "#" + id + " is not here alive, nor a carcass to butcher";
            if ((e.Alive && !IsAnimal(e)) || e.GetBehavior<EntityBehaviorHarvestable>() == null) return "#" + id + " (" + e.Code.Path + ") is no animal to butcher";
            if (e.ServerPos.DistanceTo(around) > r) return "#" + id + " is " + (int)e.ServerPos.DistanceTo(around) + " m off, beyond r=" + r;
            return WorkBlocked(e.ServerPos.AsBlockPos, forPlayer);
        }

        static bool IsCleaver(ItemStack st) => st != null && st.Collectible.Code.Path.StartsWith("cleaver-");

        /// <summary>
        /// Game that fights back hard: a grown stag or buck of the deer, moose, elk; a wild boar; wolves, bears, hyenas
        /// (23.10 iron lab: Ратмир, starving, went for a fallow buck with a flint spear — the buck killed him, 15:02).
        /// </summary>
        static bool StrongGame(Entity e)
        {
            string c = e?.Code?.Path ?? "";
            bool young = c.Contains("baby") || c.Contains("juvenile") || c.Contains("-calf") || c.Contains("-fawn");
            if (c.StartsWith("wolf") || c.StartsWith("bear") || c.StartsWith("hyena")) return !young;
            bool male = c.Contains("-male") || c.EndsWith("male") && !c.EndsWith("female");
            if ((c.StartsWith("deer") || c.StartsWith("moose") || c.StartsWith("elk")) && male) return !young;
            if (c.StartsWith("pig-wild") && male) return !young;
            return false;
        }

        /// <summary>
        /// Game that fights back, by its own type too (Beasts.cs FightsHard): StrongGame, or one that turns on the one that strikes
        /// it and hurts — a ram or a ewe (0.95 and 0.75 of the time, 7.5 and 6 a blow), a he-goat, a sow (e186 17.11 «Проба»: a
        /// bighorn ewe killed Евдокия, knife in hand, twice in a minute).
        /// </summary>
        bool FightsBack(Entity e) => StrongGame(e) || FightsHard(e);

        /// <summary>
        /// The prey struck the hunter lately, and its next blow would leave the hunter under a third of the health: the hunt
        /// is left, out of its reach first (as a player backs off from a ram that has hit him once).
        /// </summary>
        bool PreyTooHard(Entity prey)
        {
            double t;
            if (prey == null || !prey.Alive || !beastHit.TryGetValue(prey.EntityId, out t) || Seconds - t > 6) return false;
            float blow = BlowOf(prey);
            return blow >= 2 && HealthNow() - blow < 0.3f * MaxHealthNow();      // (a hen's peck ends no hunt)
        }

        /// <summary>
        /// Why strong game is not for this hunter now, or null: below 60 % of its health, hungry (under a third of the
        /// stomach: wounds heal slowly then, not at all when empty — Hunger.cs regenSpeed), or with no metal weapon (flint,
        /// stone, bare hands) — as a player keeps off a buck with a stone spear and half his blood. risk=true takes it on.
        /// </summary>
        string StrongGameWhyNot()
        {
            float hp = HealthShare();
            if (hp < 0.6f) return "my health is at " + (int)Math.Round(hp * 100) + " %";
            string hungry = HungryForFight();
            if (hungry != null) return hungry;
            int tier = 0;
            System.Func<ItemStack, bool> weapon = st => st != null && (st.Collectible.Tool == EnumTool.Spear || st.Collectible.Tool == EnumTool.Bow
                || st.Collectible.Tool == EnumTool.Sword || st.Collectible.Tool == EnumTool.Axe);
            for (int i = 0; i < bag.Count; i++) if (weapon(bag[i].Itemstack)) tier = Math.Max(tier, WeaponTier(bag[i].Itemstack));
            ItemStack held = bot.RightHandItemSlot?.Itemstack;
            if (weapon(held)) tier = Math.Max(tier, WeaponTier(held));
            return tier < 2 ? "I have no metal weapon (a stone or flint one does not stop it)" : null;
        }

        static readonly string[] WeaponMetals = { "copper", "tinbronze", "bismuthbronze", "blackbronze", "iron", "meteoriciron", "steel", "gold", "silver" };

        /// <summary>
        /// A weapon's tier: the tool tier, at least 2 for one of metal — a spear has no tool tier at all (spear.json; 02.11 on
        /// the stand a tin bronze spear counted as «no metal weapon»), its metal is its "material" variant.
        /// </summary>
        static int WeaponTier(ItemStack st)
        {
            string m = st.Collectible.Variant?["material"] ?? st.Collectible.Variant?["metal"];
            return Math.Max(st.Collectible.ToolTier, m != null && Array.IndexOf(WeaponMetals, m) >= 0 ? 2 : 0);
        }

        /// <summary>
        /// "I am hungry …" when the stomach is under a third (Hunger.cs AskBelow), else null: no fight to seek with a beast
        /// that fights back — food first: small game, fish, the stores (23.10 iron lab: Ратмир, saturation ~0, threw at a
        /// fallow buck and was killed in 2.4 s).
        /// </summary>
        string HungryForFight()
        {
            EntityBehaviorHunger h = Hunger;
            if (h == null || h.MaxSaturation <= 0 || h.Saturation / h.MaxSaturation >= AskBelow) return null;
            return "I am hungry (saturation " + (int)h.Saturation + "/" + (int)h.MaxSaturation + "): food first — small game, fish, the stores";
        }

        /// <summary>A few steps away from a beast that fights back, out of its reach, as a hunter steps off after a throw.</summary>
        IEnumerable<object> StepOffFrom(Entity beast, double keep)
        {
            Vec3d me = bot.ServerPos.XYZ, it = beast.ServerPos.XYZ;
            double dx = me.X - it.X, dz = me.Z - it.Z, len = Math.Sqrt(dx * dx + dz * dz);
            if (len >= keep) yield break;
            if (len < 0.1) { dx = 1; dz = 0; len = 1; }
            var to = new Vec3d(it.X + dx / len * (keep + 2), me.Y, it.Z + dz / len * (keep + 2));
            IEnumerator<object> walk = WalkTo(to, 1.5, 8).GetEnumerator();
            while (true)
            {
                try { if (!walk.MoveNext()) break; }
                catch (TaskFail) { break; }
                yield return walk.Current;
            }
        }

        IEnumerable<object> HuntSkill(JObject o)
        {
            string what = (string)o["what"];
            if (what != null) what = what.ToLowerInvariant();
            int r = Math.Max(8, Math.Min(96, (int?)o["r"] ?? 48));
            long[] chosen = ChosenAnimals(o["animal"]);
            int n = chosen != null ? Math.Min(16, chosen.Length) : Math.Max(1, Math.Min(4, (int?)o["n"] ?? 1));
            Vec3d around = o["x"] != null || o["pos"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            // A knife to butcher; only emptying carcasses butchered before needs none.
            bool onlyEmptying = chosen != null && Array.TrueForAll(chosen, id => IsButcheredCarcass(sapi.World.GetEntityById(id)));
            if (!onlyEmptying && BagFind(st => st.Collectible.Tool == EnumTool.Knife) < 0 && !(HeldTool() == EnumTool.Knife))
                throw new TaskFail("I need a knife to butcher what I hunt (tool knife)");
            var got = new Dictionary<string, int>();
            var onGround = new Dictionary<string, int>();      // what a full bag left by the carcass
            var killed = new List<string>();
            var bodies = new List<string>();                   // carcasses lying there before, named: to the bones
            int skeletons = 0, noSkeleton = 0;
            var tried = new HashSet<long>();
            var notStruck = new List<string>();
            int cleaverBlows = 0;
            // A bow, a sling, a spear to throw (Ranged.cs): wild game struck from afar, as a player takes game that will not
            // let one near (22.10); with=hand — only walked up to and struck, as before. Kept animals and carcasses
            // are always walked up to.
            string with = ((string)o["with"])?.ToLowerInvariant();
            bool handOnly = with == "hand" || with == "melee";
            if (!handOnly && with != null && RangedReady(with) == null) throw new TaskFail(RangedLack(with));
            var shots = new ShotTally();
            string shotKind = null;
            bool risk = (bool?)o["risk"] ?? false;
            string strongWhy = risk ? null : StrongGameWhyNot();
            var strongLeft = new List<string>();      // strong game passed over, said when nothing else was there
            for (int k = 0; k < n; k++)
            {
                // What was loosed at the one before, lying about: picked up first.
                foreach (object s in PickShots(LyingOf(shots), shots)) yield return s;
                Entity prey = null;
                if (chosen != null)
                {
                    // The one named, kept or wild alike: the choice was the resident's — but a strong wild one not when the
                    // hunter is in no state for it (risk=true takes it on).
                    prey = sapi.World.GetEntityById(chosen[k]);
                    string why = ChosenWhyNot(prey, chosen[k], around, r, ForPlayer(o));
                    // (a kept one strikes back as a wild one does — the game's «aggressiveondamage» knows no generation — save
                    // under the cleaver from the third generation on, which kills it at once)
                    int gen = prey?.WatchedAttributes.GetInt("generation", 0) ?? 0;
                    bool culls = gen >= 3 && (IsCleaver(bot.RightHandItemSlot?.Itemstack) || BagFind(IsCleaver) >= 0);
                    if (why == null && strongWhy != null && prey.Alive && FightsBack(prey) && (gen == 0 || FightsHard(prey) && !culls)
                        && !PitHolds(prey))                     // (down in a pit trap that holds it, it cannot get at the hunter: Livestock.cs)
                        why = "#" + chosen[k] + " " + prey.Code.Path + " fights back and " + strongWhy + " (risk=true to take it on)";
                    if (why != null)
                    {
                        notStruck.Add(why);
                        continue;
                    }
                }
                else
                {
                    // The nearest wild one.
                    double best = double.MaxValue;
                    foreach (Entity e in sapi.World.GetEntitiesAround(around, r, Math.Max(8, r / 2), en => IsWildGame(en, what)))
                    {
                        if (tried.Contains(e.EntityId)) continue;
                        if (strongWhy != null && FightsBack(e) && !PitHolds(e))
                        {
                            if (!strongLeft.Contains(e.Code.Path)) strongLeft.Add(e.Code.Path);
                            continue;
                        }
                        double d = e.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                        if (d < best)
                        {
                            best = d;
                            prey = e;
                        }
                    }
                    if (prey == null) break;
                }
                tried.Add(prey.EntityId);
                huntPreyId = prey.EntityId;             // struck by it: the hunt fights it, not the body's defence (Defense.cs)
                string code = prey.Code.ToShortString();
                int generation = prey.WatchedAttributes.GetInt("generation", 0);
                bool body = !prey.Alive;                // a carcass lying there: only butchered to the bones (e434)
                // A kept one (born in a pen) with a cleaver carried: the cleaver in hand, as a farmer takes it to the pen.
                if (chosen != null && !body && generation > 0 && !IsCleaver(bot.RightHandItemSlot?.Itemstack) && BagFind(IsCleaver) >= 0) Equip(IsCleaver);
                Progress((body ? "to the carcass of " : chosen != null ? "to slaughter " : "hunting ") + code
                    + (chosen != null ? " #" + prey.EntityId + ", generation " + generation : "") + " at " + P(prey.ServerPos.XYZ));
                // Up to it and strike, following it while it runs (a while).
                double until = Seconds + 90;
                bool strong = FightsBack(prey);
                while (prey.Alive && Seconds < until)
                {
                    // Struck down to under a third of its health: the hunt is left (the thinking tree's node 3 takes it from
                    // here), a step away from the beast first — no flight from beasts otherwise (15.10).
                    // Struck by it, and one more blow of its would leave under a third: out of its reach first (e186).
                    // (One that runs the hunter down — a wolf, a bear — is fought on: stepping off only bares the back.)
                    bool pursued = !body && Foe(prey) && Pursues(prey) && prey.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= 8;
                    bool tooHard = !body && !pursued && PreyTooHard(prey);
                    if (!body && !pursued && (tooHard || HealthShare() < 0.3f && !KeptAnimal(prey)))
                    {
                        foreach (object s in StepOffFrom(prey, 10)) yield return s;
                        if (tooHard)
                        {
                            NoteDanger(prey, "struck");
                            throw new TaskFail("left the hunt: " + code + " #" + prey.EntityId + " struck me for " + N(BlowOf(prey)) + " and its next blow would leave me at "
                                + (int)Math.Round(Math.Max(0, HealthNow() - BlowOf(prey))) + " of " + (int)Math.Round(MaxHealthNow())
                                + " — stepped out of its reach; not with what I carry (a spear thrown from afar, or not at all)", "hurt");
                        }
                        throw new TaskFail("wounded: my health is at " + (int)Math.Round(HealthShare() * 100) + " % — left the hunt and stepped away from "
                            + code + "; to the fire and rest before hunting again", "hurt");
                    }
                    // Down in a pit trap (Livestock.cs): struck from the pit's rim, never from down in it (03.11).
                    List<BlockPos> pitRim = PreyPitRim(prey);
                    // As near as the weapon in hand needs (a spear strikes from 3.5, not 2.2: Combat.cs WeaponRange).
                    double closeTo = Math.Max(2.2, BlowReach() - 0.6);
                    string ranged = handOnly || body || KeptAnimal(prey) || pitRim != null ? null : RangedReady(with);
                    if (ranged != null && AimNow(ranged, prey).WhyNot == null)
                    {
                        var shot = new Shot();
                        shotKind = ranged;
                        foreach (object s in Loose(ranged, prey, null, shot)) yield return s;
                        shots.Shots.Add(shot);
                        if (shot.Loosed) Progress((shot.Hit ? "hit " : "missed ") + code + " from " + (int)Math.Round(shot.Dist) + " m" + (shot.Killed ? ", dead" : ""));
                        // A strong one hit and up: out of its reach before the next throw, as a hunter steps off (it charges).
                        if (shot.Loosed && strong && prey.Alive && prey.ServerPos.DistanceTo(bot.ServerPos.XYZ) < 8)
                            foreach (object s in StepOffFrom(prey, 9)) yield return s;
                        // The last spear (arrow, stone) loosed and the game still up: what lies near fetched first.
                        if (prey.Alive && AmmoCount(ranged) == 0) foreach (object s in PickShots(LyingOf(shots), shots)) yield return s;
                        if (shot.Loosed) continue;
                    }
                    if (pitRim != null)
                    {
                        var onRim = new bool[1];
                        foreach (object s in RimToStrike(prey, pitRim, onRim)) yield return s;
                        if (!onRim[0])
                        {
                            Progress("no place on the rim of the pit reaches " + code + " #" + prey.EntityId);
                            break;
                        }
                    }
                    else if (!body && strong && Foe(prey) && prey.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= 8)
                    {
                        // Game that fights back, up close: fought as the body fights any creature (Defense.cs FightSteps — the
                        // spear at its reach, a step back after each lunge and out of its swing), then butchered below.
                        Fight hf = StartFight(prey, null, hunt: true);
                        foreach (object s in AwaitFight(hf)) yield return s;
                        if (!prey.Alive) break;
                        if (hf.Result == "died") throw new TaskFail(code + " #" + prey.EntityId + " killed me", "hurt");
                        if (hf.Result == "too hard") continue;          // the loop's own check steps off and says why
                        Progress("fought " + code + " #" + prey.EntityId + ": " + hf.Result + " (" + hf.Hits + " blows landed of " + hf.Blows + ")");
                        break;
                    }
                    else if (prey.ServerPos.DistanceTo(bot.ServerPos.XYZ) > closeTo)
                    {
                        string fail = null;
                        IEnumerator<object> walk = WalkTo(prey.ServerPos.XYZ, Math.Max(1.6, closeTo - 0.6), 20).GetEnumerator();
                        double nextAim = Seconds + 0.5;
                        while (true)
                        {
                            try
                            {
                                if (!walk.MoveNext()) break;
                            }
                            catch (TaskFail f)
                            {
                                fail = f.Message;
                                break;
                            }
                            yield return walk.Current;
                            if (!prey.Alive || prey.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= closeTo) break;
                            if (PreyTooHard(prey) || HealthShare() < 0.3f && !KeptAnimal(prey)) break;     // struck on the way: the loop's own check
                            // Near enough to loose at it, and it in sight: stopped there, as a hunter stops to draw.
                            if (ranged != null && Seconds > nextAim)
                            {
                                nextAim = Seconds + 0.5;
                                if (AimNow(ranged, prey).WhyNot == null) break;
                            }
                        }
                        if (fail != null && prey.ServerPos.DistanceTo(bot.ServerPos.XYZ) > closeTo && (ranged == null || AimNow(ranged, prey).WhyNot != null)) break;
                        continue;
                    }
                    // Up close with a bow or a sling in hand: a blade or a spear for the blow, if carried.
                    string inHand = RangedKind(bot.RightHandItemSlot?.Itemstack);
                    if (inHand == "bow" || inHand == "sling")
                        Equip(st => st.Collectible.Tool == EnumTool.Spear || st.Collectible.Tool == EnumTool.Axe || st.Collectible.Tool == EnumTool.Knife);
                    FaceTowards(prey.ServerPos.XYZ.AddCopy(0, prey.LocalEyePos.Y * 0.6, 0));
                    ItemSlot hand = bot.RightHandItemSlot;
                    ItemStack weapon = hand == null || hand.Empty ? null : hand.Itemstack;
                    float power = weapon == null ? 0.5f : Math.Max(0.5f, weapon.Collectible.GetAttackPower(weapon));
                    EnumTool? tool = weapon == null ? (EnumTool?)null : weapon.Collectible.Tool;
                    // The cleaver on a kept animal, as the game's ItemCleaver strikes for a player (its right button; the
                    // game's code runs for an EntityPlayer only): dead at once with the chance generation/3 — the third
                    // generation and later always — else a blow of 1; each stroke wears it by 1. On one born wild it is
                    // only a blade of its attack power.
                    bool cull = IsCleaver(weapon) && prey.WatchedAttributes.GetInt("generation", 0) > 0;
                    string anim = cull ? "cleaverhit" : tool == EnumTool.Axe ? "axechop" : "breakhand";
                    PlayAnim(anim);
                    yield return 0.45;
                    StopAnim(anim);
                    // The blow lands where the weapon reaches the prey's box with no wall between (short blades as before: ~2.5 m).
                    if (!prey.Alive || (pitRim != null ? !StrikesDown(prey, pitRim) : BlowTarget(prey, Math.Max(0, 2.5 - WeaponRange())) == null)) continue;
                    if (cull)
                    {
                        float chance = prey.WatchedAttributes.GetInt("generation", 0) / 3f;
                        cleaverBlows++;
                        prey.ReceiveDamage(new DamageSource
                        {
                            Source = EnumDamageSource.Entity,
                            SourceEntity = bot,
                            CauseEntity = bot,
                            Type = EnumDamageType.SlashingAttack,
                            DamageTier = 0
                        }, sapi.World.Rand.NextDouble() > chance ? 1f : 9999f);
                        weapon.Collectible.DamageItem(sapi.World, bot, hand, 1);
                        hand.MarkDirty();
                        yield return 0.6;
                        continue;
                    }
                    StrikeBlow(prey, hand, new DamageSource
                    {
                        Source = EnumDamageSource.Entity,
                        SourceEntity = bot,
                        CauseEntity = bot,
                        Type = tool == EnumTool.Spear || tool == EnumTool.Knife ? EnumDamageType.PiercingAttack
                            : tool == EnumTool.Axe ? EnumDamageType.SlashingAttack : EnumDamageType.BluntAttack,
                        DamageTier = weapon == null ? 0 : weapon.Collectible.ToolTier
                    }, power);
                    if (weapon != null && (weapon.Collectible.Tool != null || IsCleaver(weapon)))
                    {
                        weapon.Collectible.DamageItem(sapi.World, bot, hand, 1);
                        hand.MarkDirty();
                    }
                    yield return 0.6;
                }
                if (prey.Alive)
                {
                    Progress(code + " got away");
                    if (chosen != null) notStruck.Add("#" + prey.EntityId + " " + code + " still alive (I could not get to it or strike it down in 90 s)");
                    continue;
                }
                if (!body)
                {
                    killed.Add(chosen != null ? code + " #" + prey.EntityId + " (generation " + generation + ")" : code);
                    yield return 1.0;
                }
                // Butchered with a knife, as a player holds the right button on the carcass.
                string bfail = null;
                List<BlockPos> carcassRim = PreyPitRim(prey);       // down in a pit trap: butchered from its rim, reaching down
                if (carcassRim != null)
                {
                    var onRim = new bool[1];
                    foreach (object s in RimToStrike(prey, carcassRim, onRim)) yield return s;
                    if (!onRim[0]) bfail = "no place on the rim of the pit reaches it";
                }
                else
                {
                    IEnumerator<object> go = WalkTo(prey.ServerPos.XYZ, 1.6, 20).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!go.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            bfail = f.Message;
                            break;
                        }
                        yield return go.Current;
                    }
                }
                if (bfail != null && (carcassRim != null || prey.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 3))
                {
                    Progress("could not get to the carcass of " + code + ": " + bfail);
                    if (body) notStruck.Add("the carcass #" + prey.EntityId + " " + code + ": I could not get to it (" + bfail + ")");
                    continue;
                }
                FaceTowards(prey.ServerPos.XYZ);
                PlayAnim("breakhand");
                yield return ButcherSeconds(prey);
                StopAnim("breakhand");
                Vec3d lay = prey.ServerPos.XYZ;
                int bonesBefore = SkeletonsAt(lay);
                List<ItemStack> drops = Butcher(prey);
                if (SkeletonsAt(lay) > bonesBefore) skeletons++;
                else noSkeleton++;
                if (body) bodies.Add(code + " #" + prey.EntityId);
                foreach (ItemStack st in drops)
                {
                    string c = CodeOf(st);
                    int had;
                    got.TryGetValue(c, out had);
                    got[c] = had + st.StackSize;
                    // The meat is what the hunt was for: with a full bag something else goes on the ground for it, as a
                    // hungry player would (20.10 Тимофей: 37 meat by the carcasses, the bag full of clay, and he starved).
                    ItemStack rest = PutInBag(st);
                    for (int i = 0; i < 4 && rest != null && MakeRoom(b => Butchered(b)); i++) rest = PutInBag(rest);
                    if (rest != null)
                    {
                        sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.AddCopy(0, 0.5, 0));
                        int left;
                        onGround.TryGetValue(c, out left);
                        onGround[c] = left + rest.StackSize;
                    }
                }
                SaveBag();
            }
            foreach (object s in PickShots(LyingOf(shots), shots)) yield return s;
            string shotsText = shots.Shots.Count == 0 ? "" : ShotsText(shots, shotKind) + "; ";
            if (killed.Count == 0 && bodies.Count == 0 && shotsText != "")
            {
                if (chosen != null) throw new TaskFail("none of the named animals slaughtered: " + string.Join("; ", notStruck.ToArray()) + "; " + shotsText);
                throw new TaskFail("it got away (" + tried.Count + " tried); " + shotsText);
            }
            if (killed.Count == 0 && bodies.Count == 0)
            {
                if (chosen != null) throw new TaskFail("none of the named animals slaughtered: " + string.Join("; ", notStruck.ToArray()));
                if (tried.Count == 0 && strongLeft.Count > 0)
                    throw new TaskFail("only game that fights back is near (" + string.Join(", ", strongLeft.ToArray()) + ") and " + strongWhy
                        + ": I leave it — small game, the does and the young, or full health and a metal weapon (risk=true to take it on)");
                throw new TaskFail(tried.Count == 0 ? "no wild " + (what ?? "game") + " within " + r + " m of " + P(around)
                    + " (kept animals, born in pens or let out of traps, are hunted only named: animals look=true, then hunt animal=<id>)"
                    : "it got away (" + tried.Count + " tried)");
            }
            job.Status = (killed.Count == 0 ? "" : (chosen != null ? "slaughtered " : "hunted ") + string.Join(", ", killed.ToArray())
                    + (cleaverBlows > 0 ? " (" + cleaverBlows + " cleaver strokes)" : "") + "; ")
                + (bodies.Count == 0 ? "" : "carcasses lying there finished: " + string.Join(", ", bodies.ToArray()) + "; ")
                + (notStruck.Count > 0 ? "not slaughtered: " + string.Join("; ", notStruck.ToArray()) + "; " : "")
                + "butchered " + (got.Count == 0 ? "nothing" : Summary(got))
                + "; to the bones: " + (skeletons == 1 ? "1 skeleton left where the body lay" : skeletons + " skeletons left where the bodies lay")
                + (noSkeleton > 0 ? " (" + noSkeleton + " with no free cell for one beside: only the body is gone)" : "")
                + (onGround.Count == 0 ? "" : "; my bag is full: " + Summary(onGround) + " lie on the ground by me") + "; " + shotsText + CarriedText();
        }

        EnumTool? HeldTool()
        {
            ItemSlot hand = bot == null ? null : bot.RightHandItemSlot;
            return hand == null || hand.Empty ? (EnumTool?)null : hand.Itemstack.Collectible.Tool;
        }

        /// <summary>What butchering gives (meat, fat, hides, bones…): kept when room is made in a full bag.</summary>
        static bool Butchered(ItemStack st)
        {
            string p = st.Collectible.Code.Path;
            return st.Collectible.NutritionProps != null || p.Contains("meat") || p.StartsWith("fat") || p.StartsWith("hide-") || p.StartsWith("bone") || p.StartsWith("feather");
        }

        /// <summary>
        /// The carcass's drops, as the game's harvestable makes them for a player (EntityBehaviorHarvestable.GenerateDrops
        /// needs the player's stats): each drop of the animal's kind, the food ones by its weight; the carcass is harvested.
        /// One butchered before (by a player who left things in it, or by a bot before e434) is emptied as a player empties it.
        /// Then the body goes to the bones, as the game does when a player closes the emptied carcass (Inv_OnInventoryClosed →
        /// EntityBehaviorDeadDecay.DecayNow: the body despawns, a carcass-* block of bones stays). 21.10 22:55 (e434) the player:
        /// the bodies Аве butchered stayed lying as empty containers — the drops went to her bag and nobody closed them.
        /// </summary>
        List<ItemStack> Butcher(Entity carcass)
        {
            var list = new List<ItemStack>();
            var h = carcass.GetBehavior<EntityBehaviorHarvestable>();
            if (h == null) return list;
            if (h.IsHarvested)
            {
                if (h.Inventory != null)
                    foreach (ItemSlot s in h.Inventory)
                    {
                        if (s.Empty) continue;
                        list.Add(s.TakeOutWhole());
                        s.MarkDirty();
                    }
                carcass.GetBehavior<EntityBehaviorDeadDecay>()?.DecayNow();
                return list;
            }
            if (harvestDropsField == null) harvestDropsField = typeof(EntityBehaviorHarvestable).GetField("jsonDrops", BindingFlags.Instance | BindingFlags.NonPublic);
            var drops = harvestDropsField == null ? null : harvestDropsField.GetValue(h) as BlockDropItemStack[];
            if (drops != null)
            {
                float weight = Math.Max(0.5f, h.AnimalWeight);
                foreach (BlockDropItemStack d in drops)
                {
                    if (d == null) continue;
                    if (d.Tool.HasValue && d.Tool.Value != EnumTool.Knife) continue;
                    d.Resolve(sapi.World, "hunt ", carcass.Code);
                    if (d.ResolvedItemstack == null) continue;
                    FoodNutritionProperties np = d.ResolvedItemstack.Collectible.GetNutritionProperties(sapi.World, d.ResolvedItemstack, null);
                    ItemStack st = d.GetNextItemStack(np != null ? weight : 1f);
                    if (st != null && st.StackSize > 0) list.Add(st);
                    if (d.LastDrop) break;
                }
            }
            h.DropsGenerated = true;
            carcass.WatchedAttributes.SetBool("harvested", true);
            carcass.WatchedAttributes.MarkPathDirty("harvested");
            carcass.GetBehavior<EntityBehaviorDeadDecay>()?.DecayNow();
            return list;
        }
    }
}
