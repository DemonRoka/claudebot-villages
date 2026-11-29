using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        // Earthworms for fish bait, as a player gets them (19.10: «не собирают червей из земли, а только делают
        // мясную наживку… если рыбак не умеет собирать наживку в виде червей, этому нужно научиться»). The game's way
        // (ItemWormGrunter): the worm grunter (a stick and a knife) in the hand, a stick in the other, crouched, worked
        // four seconds over the top of fertile ground (fertility over 100: soil from «low» up, forest floor) or a farmland
        // bed, not frozen; worms come up as small creatures and are picked up by hand (rightclickpickup → creature-earthworm,
        // alive a day, then dead — bait still). How many: the game's own count (ModSystemWormGrunting: worms live in
        // patches, fewer in the cold; a grunted place gives about half of what is left in it and is empty for 7 days).

        const string WormItem = "creature-earthworm";
        readonly Dictionary<string, double> wormGrunted = new Dictionary<string, double>();   // place (pos/3, as the game) → day

        static string WormCell(BlockPos p) => (p.X / 3) + "," + (p.Y / 3) + "," + (p.Z / 3);

        static bool WormGround(Block b) => b != null && b.Id != 0 && (b.Fertility > 100 || b is BlockFarmland);

        /// <summary>Tops of fertile ground round the bot with open air over them (what a player can crouch and grunt on), one
        /// in each place the game counts worms by, nearest first; places this bot grunted in the last 7 days left out.</summary>
        List<BlockPos> WormSpots(Vec3d origin, int r)
        {
            var ba = sapi.World.BlockAccessor;
            var found = new List<BlockPos>();
            var cells = new HashSet<string>();
            BlockPos here = origin.AsBlockPos;
            double today = sapi.World.Calendar.TotalDays;
            for (int dx = -r; dx <= r; dx++)
            for (int dz = -r; dz <= r; dz++)
            {
                if (dx * dx + dz * dz > r * r) continue;
                for (int dy = 3; dy >= -5; dy--)
                {
                    var p = new BlockPos(here.X + dx, here.Y + dy, here.Z + dz, 0);
                    if (ba.GetChunkAtBlockPos(p) == null) break;
                    Block b = ba.GetBlock(p);
                    if (b.Id == 0) continue;
                    if (WormGround(b) && ba.GetBlock(p.UpCopy()).Id == 0 && ba.GetBlock(p.UpCopy(), BlockLayersAccess.Fluid).Id == 0
                        && !DoorForbidden(p.UpCopy(), false))
                    {
                        string cell = WormCell(p);
                        if (wormGrunted.TryGetValue(cell, out double day) && today - day < 7) break;
                        found.Add(p);
                    }
                    break;                  // the first thing from above is the top
                }
            }
            found.Sort((a, b) => origin.SquareDistanceTo(MidOf(a)).CompareTo(origin.SquareDistanceTo(MidOf(b))));
            var spread = new List<BlockPos>();
            foreach (BlockPos p in found)
                if (cells.Add(WormCell(p))) spread.Add(p);
            return spread;
        }

        /// <summary>The top of p within a crouching arm's reach: at most 2.5 m off sideways, from one block above it to the
        /// level of it (its top under the eyes).</summary>
        bool WormReach(BlockPos p)
        {
            Vec3d me = bot.ServerPos.XYZ;
            double up = me.Y - (p.Y + 1);
            return HorizDist(me, new Vec3d(p.X + 0.5, p.Y + 1, p.Z + 0.5)) <= 2.5 && up >= -0.2 && up <= 1.2;
        }

        /// <summary>Where to stand to grunt the top of p: a cell beside it (or one up or down) a body stands in, nearest the bot
        /// first; never on it (its top face is under the feet then).</summary>
        Vec3d WormStand(BlockPos p)
        {
            Vec3d best = null;
            double bestD = double.MaxValue;
            int[][] sides = { new[] {1, 0}, new[] {-1, 0}, new[] {0, 1}, new[] {0, -1} };
            foreach (int[] s in sides)
                foreach (int dy in new[] { 0, 1, -1 })
                {
                    var feet = new BlockPos(p.X + s[0], p.Y + 1 + dy, p.Z + s[1], 0);
                    if (!Standable(feet) || DoorForbidden(feet, false)) continue;
                    var v = new Vec3d(feet.X + 0.5, feet.Y, feet.Z + 0.5);
                    double d = bot.ServerPos.XYZ.SquareDistanceTo(v);
                    if (d < bestD) { best = v; bestD = d; }
                    break;
                }
            return best;
        }

        /// <summary>
        /// After a rub: the hands as they were before it (codes; null: empty) — the stick and the grunter back into the bag.
        /// The working hand first (the stick it held may be what the other hand had), then the other. A full bag leaves the
        /// grunter in the other hand, where it is harmless.
        /// </summary>
        void GruntHands(string right, string left)
        {
            ItemSlot r = bot.RightHandItemSlot, l = bot.LeftHandItemSlot;
            if (CodeOf(r) != right)
            {
                if (right != null) Equip(st => CodeOf(st) == right);
                else Unequip();
            }
            if (CodeOf(l) != left)
            {
                if (left != null) EquipLeft(st => CodeOf(st) == left);
                else if (!l.Empty)
                {
                    l.Itemstack = PutInBag(l.TakeOutWhole());
                    l.MarkDirty();
                }
            }
            KeepWorkingHandSafe();
            SaveBag();
            SyncGear();
        }

        IEnumerable<object> WormsSkill(JObject o)
        {
            NeedBot();
            int want = Math.Max(1, Math.Min(16, (int?)o["n"] ?? 4));
            int r = Math.Max(3, Math.Min(24, (int?)o["r"] ?? 12));
            int tries = Math.Max(1, Math.Min(12, (int?)o["tries"] ?? 6));
            System.Func<ItemStack, bool> grunter = st => st != null && st.Collectible is ItemWormGrunter;
            System.Func<ItemStack, bool> stick = st => st != null && st.Collectible.Code.Path == "stick";
            // The grunter is never held in the working hand: the game's code for it takes the holder for a player and throws
            // every tick of a bot's body (Items.cs PlayerOnlyInHand; 20.10 live: Ратибор, «Exception while ticking entity»,
            // server ticks 1–2 s). It comes out of the bag only for the rub, in the other hand, the stick in the working one,
            // and goes back right after (GruntHands).
            KeepWorkingHandSafe();
            if (CountCarried(grunter) == 0)
                throw new TaskFail("worms: I have no worm grunter (craft what=wormgrunter: a stick and a knife) (" + CarriedText() + ")");
            if (CountCarried(stick) == 0)
                throw new TaskFail("worms: the grunter needs a stick in the other hand, and I have no stick (" + CarriedText() + ")");
            var spots = new List<BlockPos>();
            if (o["pos"] != null || o["x"] != null)
            {
                Vec3d v = TargetOf(o);
                var p = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
                if (!WormGround(sapi.World.BlockAccessor.GetBlock(p)))
                    throw new TaskFail("worms: " + P(p) + " is " + sapi.World.BlockAccessor.GetBlock(p).Code.ToShortString()
                        + " — worms come up only from fertile ground (soil «low» and better, forest floor) or a farmland bed");
                spots.Add(p);
            }
            else spots = WormSpots(bot.ServerPos.XYZ, r);
            if (spots.Count == 0)
                throw new TaskFail("worms: no fertile ground open to the sky within " + r + " m (soil «low» and better, forest floor, a bed;"
                    + " places I worked in the last 7 days left out)");
            ModSystemWormGrunting worms = sapi.ModLoader.GetModSystem<ModSystemWormGrunting>();
            Item wormItem = sapi.World.GetItem(new AssetLocation(WormItem));
            EntityProperties wormType = sapi.World.GetEntityType(new AssetLocation("earthworm"));
            if (worms == null || wormItem == null || wormType == null) throw new TaskFail("worms: this game version has no earthworms");
            var notes = new List<string>();
            int got = 0, worked = 0, missed = 0;
            try
            {
                foreach (BlockPos p in spots)
                {
                    if (got >= want || worked >= tries) break;
                    if (sapi.World.BlockAccessor.GetClimateAt(p, EnumGetClimateMode.NowValues).Temperature <= 0)
                    {
                        notes.Add("the ground is frozen: worms won't come out");
                        break;
                    }
                    // As a player does it: crouched within arm's reach of its top, below the eyes — on it or beside it (19.10
                    // sandbox: «reach to see» sent Ратибор round a hut's corner, «caught on the way» for minutes; walking
                    // onto a cell between garden beds stopped a metre short while the ground was at hand).
                    if (!WormReach(p))
                    {
                        Vec3d feet = WormStand(p);
                        if (feet == null) { notes.Add(P(p) + ": no place to stand by it"); continue; }
                        string failed = null;
                        IEnumerator<object> walk = WalkTo(feet, 0.45, 30).GetEnumerator();
                        while (true)
                        {
                            try { if (!walk.MoveNext()) break; }
                            catch (TaskFail f) { failed = f.Message; break; }
                            yield return walk.Current;
                        }
                        if (!WormReach(p))
                        {
                            notes.Add(P(p) + ": could not get beside it" + (failed != null ? " (" + failed + ")" : ""));
                            if (++missed >= 2) { notes.Add("two places in a row out of my way: stopped"); break; }
                            continue;
                        }
                    }
                    missed = 0;
                    // For the rub only: the grunter in the other hand, the stick in the working one; after it (done, failed or
                    // stopped) the hands as they were and the grunter in the bag.
                    string hadRight = CodeOf(bot.RightHandItemSlot), hadLeft = CodeOf(bot.LeftHandItemSlot);
                    bool broke = false;
                    try
                    {
                        if (!EquipLeft(grunter)) { notes.Add("my grunter is gone"); break; }
                        if (!Equip(stick)) { notes.Add("my stick is gone"); break; }
                        SyncGear();
                        worked++;
                        bot.ServerControls.Sneak = true;
                        PlayAnim("wormgrunting");
                        double until = Seconds + 4.2;
                        while (Seconds < until)
                        {
                            FaceTowards(new Vec3d(p.X + 0.5, p.Y + 1, p.Z + 0.5));
                            yield return 0.1;
                        }
                        ItemSlot held = bot.LeftHandItemSlot;
                        if (!held.Empty && grunter(held.Itemstack))
                        {
                            held.Itemstack.Collectible.DamageItem(sapi.World, bot, held, 1);
                            held.MarkDirty();
                        }
                        broke = held.Empty || !grunter(held.Itemstack);
                    }
                    finally
                    {
                        StopAnim("wormgrunting");
                        if (bot != null)
                        {
                            bot.ServerControls.Sneak = false;
                            GruntHands(hadRight, hadLeft);
                        }
                    }
                    if (!WormGround(sapi.World.BlockAccessor.GetBlock(p))) { notes.Add(P(p) + ": the ground changed under me"); continue; }
                    wormGrunted[WormCell(p)] = sapi.World.Calendar.TotalDays;
                    // The game's count (ItemWormGrunter.OnHeldInteractStart/Stop): up to half of what the place holds.
                    float amount = worms.GetEarthWormAmount(p);
                    // Tests only (a sandbox's claudebot-debug.txt): the game's hidden count said, and debugup= worms made to
                    // come up (the pickup checked where the land has none); never on the live server.
                    bool debug = System.IO.File.Exists(System.IO.Path.Combine(Vintagestory.API.Config.GamePaths.DataPath, "claudebot-debug.txt"));
                    string dbg = debug ? " (debug: the game's amount here " + Math.Round(amount, 2) + ")" : "";
                    int up = debug && o["debugup"] != null ? (int)o["debugup"]
                        : GameMath.RoundRandom(sapi.World.Rand, (float)Math.Min(0.5, sapi.World.Rand.NextDouble()) * amount);
                    if (up <= 0)
                    {
                        notes.Add(P(p) + ": none came up" + dbg);
                        if (broke) { notes.Add("my grunter broke"); break; }
                        continue;
                    }
                    worms.AddHarvest(p, up);
                    var crawling = new List<Entity>();
                    for (int i = 0; i < up; i++)
                    {
                        Entity e = sapi.World.ClassRegistry.CreateEntity(wormType);
                        double x = p.X + sapi.World.Rand.NextDouble(), z = p.Z + sapi.World.Rand.NextDouble();
                        e.ServerPos.SetPos(x, p.Y + 1, z);
                        e.Pos.SetPos(x, p.Y + 1, z);
                        e.ServerPos.Yaw = e.Pos.Yaw = (float)(sapi.World.Rand.NextDouble() * 2 * Math.PI);
                        sapi.World.SpawnEntity(e);
                        crawling.Add(e);
                    }
                    int here = 0;
                    yield return 0.5;
                    foreach (Entity e in crawling)
                    {
                        if (!e.Alive) continue;
                        if (HorizDist(bot.ServerPos.XYZ, e.ServerPos.XYZ) > 2)
                        {
                            IEnumerator<object> walk = WalkTo(e.ServerPos.XYZ, 1.2, 8).GetEnumerator();
                            while (true)
                            {
                                try { if (!walk.MoveNext()) break; }
                                catch (TaskFail) { break; }
                                yield return walk.Current;
                            }
                        }
                        if (!e.Alive || HorizDist(bot.ServerPos.XYZ, e.ServerPos.XYZ) > 3) continue;
                        FaceTowards(e.ServerPos.XYZ);
                        PlayAnim("interactstatic");
                        yield return 0.3;
                        StopAnim("interactstatic");
                        ItemStack rest = PutInBag(new ItemStack(wormItem, 1));
                        if (rest != null) { notes.Add("my bag is full: a worm left crawling at " + P(e.ServerPos.XYZ)); continue; }
                        e.Die(EnumDespawnReason.PickedUp);
                        here++;
                        got++;
                    }
                    SaveBag();
                    notes.Add(P(p) + ": " + up + " came up, picked " + here + dbg);
                    Progress("worms: " + got + "/" + want);
                    if (broke) { notes.Add("my grunter broke"); break; }
                }
            }
            finally
            {
                SaveBag();
                SyncGear();
                KeepWorkingHandSafe();
            }
            string summary = "worms: got " + got + " earthworm(s) from " + worked + " place(s)"
                + (notes.Count > 0 ? "; " + string.Join("; ", notes) : "");
            if (got == 0)
                throw new TaskFail(summary + (worked > 0 ? "; worms keep to patches: try farther off, on richer soil or a garden bed, "
                    + "or in warmer weather (a worked place is empty for about 7 days)" : ""));
            job.Status = summary;
        }
    }
}
