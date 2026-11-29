using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// Door debt: a door or gate the bot opened on its way stays on its list until it is shut — by the bot or by anyone —
    /// even when the walk through it broke off (a new order, a fight, the server stopping, the bot's death). Its body pays
    /// the debt as a decent player does: in passing, when the door is within reach and the bot walks away from it or
    /// stands by it; with nothing to do, it walks back to one up to 64 m off. A door someone (a player, a bot, a beast)
    /// stands in is not shut on them; a door that is gone or already shut drops off the list. Doors opened by players, or
    /// by the bot's own explicit `door open` order (wanted open), are no debt. The list is kept in the bot's savegame
    /// memory (SaveMemory "doors"), so a restart in the middle of a walk does not forget it.
    /// Open doors let animals out and the cold in. The persistent list was inspired by Vintage Bot Story (Metalismatic).
    /// The bot's server-side movement keeps the door open while the bot is passing through (HoldingDoors).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        class OwedDoor
        {
            public BlockPos Pos;
            public double At;               // when it was opened (Seconds of this run; one loaded from the save: at the load)
            public BotJob Job;              // the work that opened it
            public bool Held;               // its passage still going on (HoldingDoors): the walk shuts it itself
            public double TripAt = -1;      // the last walk back to it with nothing to do
            public int Trips;
            public double LastDist = -1;    // horizontal distance a second ago: walking away from it or towards it
            public string Waiting = "";     // why it is not shut yet (state.json)
        }

        readonly List<OwedDoor> owedDoors = new List<OwedDoor>();
        BotJob doorHoldJob;
        int doorHoldDepth;
        Vec3d doorDebtLastPos;
        int doorTripJobs;

        const int MaxOwedDoors = 8;             // more than that: the oldest is given up
        const double DoorShutReach = 3.2;       // eyes to the door's middle, as a hand reaches
        const double DoorTripRange = 64;        // with nothing to do: back to an open door this far
        const double DoorTripAfter = 5;         // seconds open before a walk back to it
        const double DoorTripEvery = 120;
        const int DoorTripsMax = 4;             // walks back that did not shut it: then only in passing

        /// <summary>The bot opened this door or gate on its way: owed until shut.</summary>
        void OweDoor(BlockPos p)
        {
            if (p == null) return;
            bool held = doorHoldDepth > 0 && doorHoldJob != null && doorHoldJob == job;
            foreach (OwedDoor d in owedDoors)
            {
                if (!d.Pos.Equals(p)) continue;
                d.At = Seconds;
                d.Job = job;
                d.Held = held;
                d.Trips = 0;
                d.TripAt = -1;
                return;
            }
            owedDoors.Add(new OwedDoor { Pos = p.Copy(), At = Seconds, Job = job, Held = held });
            if (owedDoors.Count > MaxOwedDoors)
            {
                OwedDoor old = owedDoors[0];
                owedDoors.RemoveAt(0);
                Log("door debt: more than " + MaxOwedDoors + " open doors behind me; the oldest, at " + P(old.Pos) + ", is given up");
            }
        }

        /// <summary>The door is shut (by the bot's hand, SetDoor): off the list.</summary>
        void PaidDoor(BlockPos p)
        {
            if (p == null || owedDoors.Count == 0) return;
            owedDoors.RemoveAll(d => d.Pos.Equals(p));
        }

        /// <summary>
        /// A passage through a door (ThroughDoor, leading a beast through a gate): the doors it opens are its own to shut
        /// while it goes on; once it is over — done, failed, stopped, broken off by a new order — they are debt.
        /// </summary>
        IEnumerable<object> HoldingDoors(IEnumerable<object> passage)
        {
            BotJob mine = job;
            if (doorHoldJob != mine)
            {
                doorHoldJob = mine;
                doorHoldDepth = 0;
            }
            doorHoldDepth++;
            try
            {
                foreach (object s in passage) yield return s;
            }
            finally
            {
                if (doorHoldJob == mine && --doorHoldDepth <= 0)
                {
                    doorHoldDepth = 0;
                    doorHoldJob = null;
                    foreach (OwedDoor d in owedDoors) if (d.Job == mine) d.Held = false;
                }
            }
        }

        bool DoorHeld(OwedDoor d) => d.Held && d.Job != null && d.Job == job;

        /// <summary>Someone else (a player, a bot, a beast) in the doorway: the door is not shut on them.</summary>
        Entity InDoorway(BlockPos door)
        {
            var c = new Vec3d(door.X + 0.5, door.Y + 1, door.Z + 0.5);
            Entity[] near = sapi.World.GetEntitiesAround(c, 2.5f, 3f, e => e != null && e.Alive && e != bot && !(e is EntityItem) && e.CollisionBox != null);
            if (near == null) return null;
            foreach (Entity e in near)
                if (BodyInCell(e, door)) return e;
            return null;
        }

        /// <summary>Whether the entity's body is in the door's column (its cell, the one over it, under it for a high sill).</summary>
        static bool BodyInCell(Entity e, BlockPos door)
        {
            Cuboidf box = e.CollisionBox;
            double x = e.ServerPos.X, y = e.ServerPos.Y, z = e.ServerPos.Z;
            return x + box.X2 > door.X && x + box.X1 < door.X + 1
                && z + box.Z2 > door.Z && z + box.Z1 < door.Z + 1
                && y + box.Y2 > door.Y - 0.5 && y + box.Y1 < door.Y + 2;
        }

        /// <summary>Why the bot cannot shut this one right now, or null when it can.</summary>
        string DoorShutBlocker(OwedDoor d, bool moved)
        {
            Vec3d me = bot.ServerPos.XYZ;
            var c = new Vec3d(d.Pos.X + 0.5, d.Pos.Y + 0.5, d.Pos.Z + 0.5);
            double h = HorizDist(me, c), last = d.LastDist;
            d.LastDist = h;
            if (bot.ServerPos.Dimension != d.Pos.dimension) return "far";
            if (EyeAt(me).DistanceTo(c) > DoorShutReach) return "far";
            if (BodyInCell(bot, d.Pos)) return "I stand in its doorway";
            Entity who = InDoorway(d.Pos);
            if (who != null) return (who is EntityPlayer ep && ep.Player != null ? ep.Player.PlayerName : who.Code.Path) + " stands in it";
            // At some work: only in passing — walking away from it, or standing still by it (not walking up to go through it).
            if (job != null && !(last >= 0 && h > last + 0.15) && moved) return "walking by it";
            return null;
        }

        /// <summary>Every second: the doors shut by now off the list, one in reach shut, and with nothing to do a walk back to one.</summary>
        void DoorDebtTick()
        {
            if (owedDoors.Count == 0) return;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int i = owedDoors.Count - 1; i >= 0; i--)
            {
                OwedDoor d = owedDoors[i];
                if (ba.GetChunkAtBlockPos(d.Pos) == null)
                {
                    d.Waiting = "its place is not loaded";
                    continue;
                }
                bool opened;
                bool isDoor = IsDoor(d.Pos, out opened);
                if (isDoor && opened) continue;
                owedDoors.RemoveAt(i);
                if (!DoorHeld(d) && Seconds - d.At > 3)
                    Log("door debt: the door at " + P(d.Pos) + " is " + (isDoor ? "shut by someone" : "gone") + " — off my list");
            }
            if (bot == null || !bot.Alive || owedDoors.Count == 0)
            {
                doorDebtLastPos = null;
                return;
            }
            Vec3d me = bot.ServerPos.XYZ;
            bool moved = doorDebtLastPos == null || HorizDist(me, doorDebtLastPos) > 0.05;
            doorDebtLastPos = me.Clone();
            OwedDoor shut = null;
            foreach (OwedDoor d in owedDoors)
            {
                if (DoorHeld(d))
                {
                    d.Waiting = "passing through it";
                    d.LastDist = -1;
                    continue;
                }
                if (ba.GetChunkAtBlockPos(d.Pos) == null) continue;
                string why = DoorShutBlocker(d, moved);
                if (why == null && shut == null) shut = d;
                else d.Waiting = why ?? "";
            }
            if (shut != null)
            {
                ShutOwedDoor(shut);
                return;
            }
            DoorTrip();
        }

        /// <summary>Shuts it as a player's click does, in passing: no stop of the work in hand.</summary>
        void ShutOwedDoor(OwedDoor d)
        {
            if (job == null)
            {
                FaceTowards(new Vec3d(d.Pos.X + 0.5, d.Pos.Y + 0.5, d.Pos.Z + 0.5));
                PlayAnim("interactstatic");
                sapi.Event.RegisterCallback(dt => StopAnim("interactstatic"), 350);
            }
            SetDoor(d.Pos, false);          // off the list there, once shut (SetDoor → PaidDoor)
            bool opened;
            if (IsDoor(d.Pos, out opened) && opened)
            {
                d.Waiting = "did not shut";
                return;
            }
            string code = sapi.World.BlockAccessor.GetBlock(d.Pos).Code.ToShortString();
            Log("door debt: shut the " + code + " at " + P(d.Pos) + " that I had left open " + (int)(Seconds - d.At) + " s ago"
                + (job != null ? " (in passing, at " + job.Verb + ")" : ""));
        }

        /// <summary>With nothing to do: back to the nearest open door it owes, as a quiet job any order replaces (Idle.cs).</summary>
        void DoorTrip()
        {
            if (job != null || queue.Count > 0 || eatUntil > 0 || holding || ReceivingNow) return;
            Vec3d me = bot.ServerPos.XYZ;
            OwedDoor best = null;
            double bestD = double.MaxValue;
            foreach (OwedDoor d in owedDoors)
            {
                if (d.Waiting != "far" && d.Waiting != "I stand in its doorway") continue;     // waits for one in it, or not loaded
                if (Seconds - d.At < DoorTripAfter || d.Trips >= DoorTripsMax) continue;
                if (d.TripAt >= 0 && Seconds - d.TripAt < DoorTripEvery) continue;
                if (bot.ServerPos.Dimension != d.Pos.dimension || Math.Abs(d.Pos.Y - me.Y) > 16) continue;
                double h = HorizDist(me, new Vec3d(d.Pos.X + 0.5, d.Pos.Y, d.Pos.Z + 0.5));
                if (h > DoorTripRange || h >= bestD) continue;
                best = d;
                bestD = h;
            }
            if (best == null) return;
            best.TripAt = Seconds;
            best.Trips++;
            queue.Add(new BotJob { Id = "idle-door" + (++doorTripJobs), Verb = "shutdoor", Args = new JObject { ["steps"] = "off" },
                Steps = ShutDoorTrip(best.Pos.Copy()).GetEnumerator() });
            Log("door debt: back to the open door at " + P(best.Pos) + " (" + (int)bestD + " m) to shut it");
        }

        /// <summary>Up to the door, out of its doorway, a wait while someone stands in it, and shut.</summary>
        IEnumerable<object> ShutDoorTrip(BlockPos door)
        {
            bool opened;
            if (!IsDoor(door, out opened) || !opened)
            {
                PaidDoor(door);
                job.Status = "the door at " + P(door) + " is shut already";
                yield break;
            }
            string code = sapi.World.BlockAccessor.GetBlock(door).Code.ToShortString();
            job.Status = "to shut the " + code + " at " + P(door) + " I left open";
            BlockPos sa, sb;
            if (EyeAt(bot.ServerPos.XYZ).DistanceTo(new Vec3d(door.X + 0.5, door.Y + 0.5, door.Z + 0.5)) > 3.5 && DoorSides(door, out sa, out sb))
            {
                Vec3d me = bot.ServerPos.XYZ;
                foreach (object step in ReachFor(me.DistanceTo(Center(sa)) <= me.DistanceTo(Center(sb)) ? sa : sb)) yield return step;
            }
            foreach (object step in ReachFor(door)) yield return step;
            if (BodyInCell(bot, door))
            {
                BlockPos a, b;
                if (DoorSides(door, out a, out b))
                {
                    BlockPos side = bot.ServerPos.XYZ.DistanceTo(Center(a)) <= bot.ServerPos.XYZ.DistanceTo(Center(b)) ? a : b;
                    bool[] ok = { false };
                    // To the middle of the cell beside it: «near the middle» (0.4) still left a shoulder in the doorway.
                    foreach (object step in StepTo(Center(side), 0.12, 3, ok)) yield return step;
                }
                if (BodyInCell(bot, door)) throw new TaskFail("I stand in the doorway of the " + code + " at " + P(door) + " and cannot step out of it");
            }
            double until = Seconds + 30;
            Entity who;
            while ((who = InDoorway(door)) != null && Seconds < until)
            {
                job.Status = "waiting: " + who.Code.Path + " stands in the doorway of the " + code + " at " + P(door);
                yield return 0.5;
            }
            if (!IsDoor(door, out opened) || !opened)
            {
                PaidDoor(door);
                job.Status = "the door at " + P(door) + " was shut meanwhile";
                yield break;
            }
            if (who != null)
            {
                job.Status = "left the " + code + " at " + P(door) + " open: " + who.Code.Path + " stands in it (still owed)";
                yield break;
            }
            FaceTowards(new Vec3d(door.X + 0.5, door.Y + 0.5, door.Z + 0.5));
            PlayAnim("interactstatic");
            yield return 0.3;
            StopAnim("interactstatic");
            SetDoor(door, false);
            if (IsDoor(door, out opened) && opened) throw new TaskFail("the " + code + " at " + P(door) + " did not shut");
            job.Status = "shut the " + sapi.World.BlockAccessor.GetBlock(door).Code.ToShortString() + " at " + P(door) + " that I had left open";
            Log("door debt: " + job.Status);
        }

        /// <summary>For the state: the doors it owes, with why each is not shut yet.</summary>
        JArray DoorDebtJson()
        {
            if (owedDoors.Count == 0) return null;
            var a = new JArray();
            foreach (OwedDoor d in owedDoors)
                a.Add(new JObject { ["pos"] = new JArray(d.Pos.X, d.Pos.Y, d.Pos.Z), ["openS"] = (int)(Seconds - d.At), ["why"] = DoorHeld(d) ? "passing through it" : d.Waiting });
            return a;
        }

        void SaveDoorDebt(JObject m)
        {
            if (owedDoors.Count == 0) return;
            var a = new JArray();
            foreach (OwedDoor d in owedDoors) a.Add(new JArray(d.Pos.X, d.Pos.Y, d.Pos.Z, d.Pos.dimension));
            m["doors"] = a;
        }

        void LoadDoorDebt(JObject m)
        {
            owedDoors.Clear();
            if (!(m["doors"] is JArray a)) return;
            foreach (JToken t in a)
            {
                if (!(t is JArray p) || p.Count < 3) continue;
                var pos = new BlockPos((int)p[0], (int)p[1], (int)p[2], p.Count > 3 ? (int)p[3] : 0);
                owedDoors.Add(new OwedDoor { Pos = pos, At = Seconds });
            }
            if (owedDoors.Count > 0) Log("door debt: " + owedDoors.Count + " door(s) left open before the restart, to shut");
        }
    }
}
