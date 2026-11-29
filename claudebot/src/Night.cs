using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The night, as a player lives it: sleep lies down in a bed (mounts it, as a player does) till morning; rest sits
    /// down on the ground by a fire, keeps it burning and lights the bag's torches at it; and where it is dark a bot at
    /// work or on its way holds a lit torch in its left hand (only seen in the hand: the game lights the ground round a
    /// held torch for players alone, so where it works long in the dark it puts one down).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>The game's total hours at which the hour `until` (6 by default) comes next. That hour just gone (more
        /// than MaxNightAhead to the next one): no rest at all — the morning came (25.10 Железный Брод: a night skipped
        /// while the bodies rested, and at 06:01 a «rest until=6» waited a whole day for the next six; six residents sat till
        /// 10:40 and their work never began).</summary>
        double WakeAt(JObject o)
        {
            double until = (double?)o["until"] ?? 6.0;
            IGameCalendar cal = sapi.World.Calendar;
            double ahead = (until - cal.HourOfDay + 24.0) % 24.0;
            if ((double?)o["hours"] != null) ahead = Math.Max(0.1, (double)o["hours"]);
            else if (ahead > MaxNightAhead)
                throw new TaskFail(string.Format("the morning came: it is {0:0.0} o'clock, past {1:0} — no rest till the next night",
                    cal.HourOfDay, until));
            return cal.TotalHours + ahead;
        }

        /// <summary>Hours to `until` beyond which it is taken as just gone (a rest from 22:00 till 6 is 8 hours ahead).</summary>
        const double MaxNightAhead = 16.0;

        /// <summary>Travel is not rest: durations start at the bed/seat; a missed clock deadline stays missed.</summary>
        double RestWakeAt(JObject o, double requestedWakeAt)
        {
            if (o["hours"] != null) return WakeAt(o);
            if (sapi.World.Calendar.TotalHours >= requestedWakeAt)
                throw new TaskFail("rest deadline passed while approaching; no rest taken");
            return requestedWakeAt;
        }

        string ClockText()
        {
            double h = sapi.World.Calendar.HourOfDay;
            return ((int)h).ToString("00") + ":" + ((int)((h - Math.Floor(h)) * 60)).ToString("00");
        }

        /// <summary>
        /// Why the bed let the bot go before its hour, as the game's bed does (BlockEntityBed.RestPlayer): rested — its
        /// tiredness down to nothing (with the night hurried that is minutes: 18.10 e265 Чеслава lay down three times in a
        /// minute, up after 5 s each, «the bed is gone, or a storm», and her agent went to bed again); a temporal storm; the
        /// bed broken.
        /// </summary>
        string WhyUpEarly(BlockPos bed)
        {
            if (BedAt(bed) == null) return "the bed is gone";
            var stab = sapi.ModLoader.GetModSystem<SystemTemporalStability>();
            if (stab != null && stab.StormStrength > 0 && sapi.World.Config.GetString("temporalStormSleeping", "0") == "0")
                return "a temporal storm: no sleeping through it";
            var tired = bot.GetBehavior("tiredness") as EntityBehaviorTiredness;
            if (tired != null && tired.Tiredness <= 0.05f)
                return "rested: not tired any more, the bed lets no rested one lie — for the rest of the night rest by a fire or at home (rest), no more sleep";
            return "the bed let me go";
        }

        /// <summary>The bed's block entity (it sits in the head; the feet point to it), or null.</summary>
        BlockEntityBed BedAt(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(p);
            if (!(b is BlockBed)) return null;
            if (b.LastCodePart(1) == "feet")
            {
                BlockFacing side = BlockFacing.FromCode(b.LastCodePart(0));
                if (side == null) return null;
                p = p.AddCopy(side.Opposite);
            }
            return ba.GetBlockEntity(p) as BlockEntityBed;
        }

        /// <summary>
        /// Order "sleep": bed=[x,y,z], else the nearest free bed round x,z (or the bot) within r (24); walks to it, lies
        /// down and sleeps till until= (6 o'clock) or hours=, or till a new order. Gets up by the bed, as a player does.
        /// </summary>
        IEnumerable<object> SleepSkill(JObject o)
        {
            var at = o["bed"] as JArray;
            BlockEntityBed be = null;
            if (at != null && at.Count >= 3) be = BedAt(new BlockPos((int)at[0], (int)at[1], (int)at[2], 0));
            else
            {
                Vec3d c = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
                int r = Math.Max(4, Math.Min(48, (int?)o["r"] ?? 24));
                foreach (BlockPos p in FindBlocks(c, r, 8, b => b is BlockBed, 16))
                {
                    BlockEntityBed cand = BedAt(p);
                    if (cand != null && (cand.MountedBy == null || cand.MountedBy == bot)) { be = cand; break; }
                }
                if (be == null) throw new TaskFail("no free bed within " + r + " m of " + P(c));
            }
            if (be == null) throw new TaskFail("no bed there");
            if (be.MountedBy != null && be.MountedBy != bot) throw new TaskFail("someone sleeps in the bed at " + P(be.Pos));
            string why = WorkBlocked(be.Pos, ForPlayer(o));
            if (why != null) throw new TaskFail(why);
            double wakeAt = WakeAt(o);
            foreach (object s in ReachFor(be.Pos)) yield return s;
            // Fed before the night, from the bag, as a player eats before bed (23.10 «Древо мыслей»: the residents woke at
            // the edge of hunger and starved on the morning's first errand).
            var supper = new int[1];
            foreach (object s in EatUpTo(MealTo, supper)) yield return s;
            if (supper[0] > 0) Progress("ate " + supper[0] + " before the night");
            wakeAt = RestWakeAt(o, wakeAt);
            ResetBody();
            // A bed that still holds this bot from before a restart (the bed saved it, the body did not): let go first.
            if (be.MountedBy == bot && bot.MountedOn != be) be.DidUnmount(bot);
            // Lying in it already (put back there when the world loaded): sleeps on.
            if (bot.MountedOn != be && !bot.TryMount(be)) throw new TaskFail("could not lie down in the bed at " + P(be.Pos));
            Progress("lay down in the bed at " + P(be.Pos) + " at " + ClockText());
            string woke = "morning came";
            try
            {
                FallAsleep(wakeAt);     // all the bots asleep at night: the night hurries (NightSkip.cs)
                while (sapi.World.Calendar.TotalHours < wakeAt)
                {
                    yield return 5.0;
                    if (bot == null || !bot.Alive) yield break;
                    if (bot.MountedOn == null)
                    {
                        woke = "got up early (" + WhyUpEarly(be.Pos) + ")";
                        break;
                    }
                }
            }
            finally
            {
                WakeUp();
                if (bot != null && bot.MountedOn != null) bot.TryUnmount();
            }
            job.Status = "slept in the bed at " + P(be.Pos) + " till " + ClockText() + ": " + woke;
        }

        /// <summary>
        /// Order "rest": by the firepit firepit=[x,y,z], else the nearest one round x,z (or the bot) within r (24); sits
        /// down on the ground by it, lights the bag's torches at it while it burns and rests till until= (6 o'clock) or
        /// hours=, or till a new order. tend=true: keeps it burning too (peat or firewood from the bag; lights it with a lit
        /// torch or a firestarter). No fire: rests where it is.
        /// 12.11: «НПС могут подойти к деревенскому костру и начать жечь дрова просто так» — a sit by the fire
        /// burns nothing of its own unless asked to (tend=true).
        /// </summary>
        IEnumerable<object> RestSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos fp = null;
            var at = o["firepit"] as JArray;
            bool gathering = (bool?)o["gather"] ?? false;
            bool tend = (bool?)o["tend"] ?? false;
            if (at != null && at.Count >= 3) fp = new BlockPos((int)at[0], (int)at[1], (int)at[2], 0);
            else if (!gathering)
            {
                Vec3d c = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
                int r = Math.Max(4, Math.Min(48, (int?)o["r"] ?? 24));
                foreach (BlockPos p in FindBlocks(c, r, 8, b => b is BlockFirepit && b.Code.Path.IndexOf("construct", StringComparison.Ordinal) < 0, 8))
                {
                    // Not a fire in another's claim (25.10 «Железный Брод»: the night's rest by the fire inside the trader's
                    // house — the residents sat round its walls and circled them, never reaching it).
                    if (ba.GetBlockEntity(p) is BlockEntityFirepit && !ForeignStore(p, ForPlayer(o))) { fp = p; break; }
                }
            }
            if (fp != null && !(ba.GetBlockEntity(fp) is BlockEntityFirepit)) throw new TaskFail("no firepit at " + P(fp));
            double wakeAt = WakeAt(o);
            Vec3d fire = fp == null ? null : new Vec3d(fp.X + 0.5, fp.Y + 0.3, fp.Z + 0.5);
            int fed = 0, lit = 0, torches = 0;
            string note = fire == null ? "no fire near: rested where I was" : null;
            ResetBody();
            try
            {
                restSeat = null;
                if (gathering)
                {
                    foreach (object s in WalkToGathering(TargetOf(o))) yield return s;
                    note = "at the meeting place";
                }
                if (fire != null)
                {
                    foreach (object s in WalkToRestSeat(fire)) yield return s;
                    // Within 2.9, not 2.2: a hearth raised a block (the base's forge) is 2.9 from where one can stand by
                    // it, and the walk ended «stuck on the way, 2.92 m left» (13.10 Клод, twice) — no rest at all.
                    if (restSeat == null && bot.ServerPos.XYZ.DistanceTo(fire) > 3.0)
                        foreach (object s in WalkTo(fire, 2.9)) yield return s;
                }
                double nextLook = 0;
                bool resting = false;
                while (!resting || sapi.World.Calendar.TotalHours < wakeAt)
                {
                    if (bot == null || !bot.Alive) yield break;
                    if (fire != null && fp != null)
                    {
                        if (restSeat != null && (!RestSeatFree(restSeat, fire) || !OnRestSeat(restSeat)))
                        {
                            restSeat = null;
                            foreach (object s in WalkToRestSeat(fire)) yield return s;
                        }
                        // Already near a fire is not necessarily a safe seat. A
                        // relocation or another body can leave us inside its heat
                        // even though the >3m approach above needs no walking.
                        if (HorizDist(bot.ServerPos.XYZ, fire) < 1.6)
                        {
                            bot.ServerControls.FloorSitting = false;
                            foreach (object s in StepBackFromFire(fp)) yield return s;
                            if (HorizDist(bot.ServerPos.XYZ, fire) < 1.6)
                                throw new TaskFail("too close to the fire: no safe resting place reached");
                            Progress("stepped away from the fire before resting");
                        }
                        FaceTowards(fire);
                    }
                    if (!resting)
                    {
                        wakeAt = RestWakeAt(o, wakeAt);
                        // The night by the fire, a nap too: the hurried night (NightSkip.cs, at night only) never runs past
                        // the first waking, so a nap's end comes on time (20.10 lab: a soul's «отдых 120, сплю до утра» held
                        // the night for all).
                        FallAsleep(wakeAt);
                        Progress("sat down to rest" + (fp != null ? " by the fire at " + P(fp) : "") + " at " + ClockText());
                        resting = true;
                    }
                    bot.ServerControls.FloorSitting = true;
                    if (fp != null && Seconds >= nextLook)
                    {
                        nextLook = Seconds + 15;
                        var be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                        if (be == null)
                        {
                            fp = null;
                            note = "the fire is gone";
                        }
                        else if (be.IsBurning)
                        {
                            // Only peat and firewood (FireFuelRank ≤ 1): no building parts, sticks or smithing charcoal.
                            if (tend && Feed(be, 2, false)) fed++;
                            torches += LightTorchesAt(fp);
                        }
                        else if (!tend) note = "the fire is out (not lit: rest tend=true keeps it burning)";
                        else if (!be.Inventory[0].Empty || BagFind(st => FireFuelRank(st) == 0 || FireFuelRank(st) == 1) >= 0)
                        {
                            // Up to light it again, then down again.
                            bot.ServerControls.FloorSitting = false;
                            IEnumerator<object> light = LightFirepit(fp, false).GetEnumerator();
                            string fail = null;
                            while (true)
                            {
                                try
                                {
                                    if (!light.MoveNext()) break;
                                }
                                catch (TaskFail f)
                                {
                                    fail = f.Message;
                                    break;
                                }
                                yield return light.Current;
                            }
                            if (fail == null) lit++;
                            else note = "could not light the fire: " + fail;
                            if (fail != null) nextLook = Seconds + 600;
                            if (restSeat != null && fire != null)
                                foreach (object s in WalkToRestSeat(fire)) yield return s;
                            if (restSeat == null && fire != null && bot.ServerPos.XYZ.DistanceTo(fire) > 3.0)
                            {
                                foreach (object s in WalkTo(fire, 2.9)) yield return s;
                            }
                        }
                        else note = "no peat or firewood for the fire";
                    }
                    yield return 3.0;
                }
            }
            finally
            {
                restSeat = null;
                gatheringSeat = null;
                WakeUp();
                if (bot != null) bot.ServerControls.FloorSitting = false;
            }
            job.Status = "rested " + (fp != null ? "by the fire at " + P(fp) : "") + " till " + ClockText()
                + (lit > 0 ? "; lit the fire " + lit + "x" : "") + (fed > 0 ? "; fed it " + fed + "x" : "")
                + (torches > 0 ? "; lit " + torches + " torch(es)" : "") + (note != null ? "; " + note : "") + "; " + CarriedText();
        }

        /// <summary>Unlit torches in the bag catch at a burning fire within reach: how many.</summary>
        int LightTorchesAt(BlockPos fp)
        {
            if (bot == null || bot.ServerPos.XYZ.DistanceTo(new Vec3d(fp.X + 0.5, fp.Y + 0.5, fp.Z + 0.5)) > 3.5) return 0;
            int n = 0;
            for (int i = 0; i < bag.Count; i++)
            {
                if (bag[i].Empty) continue;
                string path = bag[i].Itemstack.Collectible.Code.Path;
                if (!path.StartsWith("torch-") || path.IndexOf("-extinct-", StringComparison.Ordinal) < 0) continue;
                Block lit = sapi.World.GetBlock(new AssetLocation(bag[i].Itemstack.Collectible.Code.Domain, path.Replace("-extinct-", "-lit-")));
                if (lit == null) continue;
                n += bag[i].StackSize;
                bag[i].Itemstack = new ItemStack(lit, bag[i].StackSize);
                bag[i].MarkDirty();
            }
            if (n > 0)
            {
                SaveBag();
                SyncGear();
            }
            return n;
        }

        // ---- a torch in the hand where it is dark ----

        double torchNext, torchIdleSince;

        /// <summary>
        /// Every couple of seconds: in the dark (block and sky light under 7) a bot at work or walking takes a lit torch
        /// from its bag into the empty left hand; in the light (9 and more), lying or sitting, or idle a while, puts it back.
        /// </summary>
        void TorchTick()
        {
            // In a bed with no sleep going on (the world put the bot back into the bed it lay in before a restart, and
            // nothing would get it up): up at once, beside the bed.
            // The active sleep coroutine owns the mount, including a sleep
            // step inside seq. The outer job's verb is not the current activity.
            if (bot != null && bot.Alive && bot.MountedOn is BlockEntityBed && SleepsTill < 0) bot.TryUnmount();
            if (bot == null || !bot.Alive || Seconds < torchNext) return;
            torchNext = Seconds + 2;
            ItemSlot left = bot.LeftHandItemSlot;
            if (left == null) return;
            bool holding = !left.Empty && IsLitTorch(left.Itemstack);
            bool resting = bot.MountedOn != null || bot.ServerControls.FloorSitting;
            bool busy = job != null || bot.ServerControls.TriesToMove;
            if (busy) torchIdleSince = Seconds;
            int light = sapi.World.BlockAccessor.GetLightLevel(bot.ServerPos.AsBlockPos.UpCopy(), EnumLightLevelType.MaxTimeOfDayLight);
            if (!holding)
            {
                if (light >= 7 || resting || !busy || !left.Empty) return;
                int i = BagFind(IsLitTorch);
                if (i < 0) return;
                if (bag[i].TryPutInto(sapi.World, left, 1) > 0)
                {
                    bag[i].MarkDirty();
                    left.MarkDirty();
                    SaveBag();
                    SyncGear();
                }
                return;
            }
            if (light >= 9 || resting || Seconds - torchIdleSince > 20)
            {
                ItemStack rest = PutInBag(left.TakeOutWhole());
                if (rest != null) left.Itemstack = rest;
                left.MarkDirty();
                SaveBag();
                SyncGear();
            }
        }
    }
}
