using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Animals led on a rope, as a player leads them (21.10, e435: «использовать верёвку для возвращения тех, кто
    /// успеют выйти, обратно»). It is the game's own rope: ItemRope.OnHeldInteractStart with the animal under the cursor
    /// ties it (EntityBehaviorRopeTieable: sheep and pigs from the 2nd generation, a tame elk any; not someone else's own),
    /// the animal's AI task followleadholder walks after whoever holds the other end once it is more than 2 m off, and the
    /// same click on it unties it. With no player near the game neither thinks for a creature nor moves it (State Inactive,
    /// IsTracked 0): while it is led the mod lets its AI tick and steps its physics, as for the bot's own body (Body.cs).
    ///
    ///   lead [animal=&lt;id&gt;[,&lt;id&gt;…]] [pos=x,y,z | x= y= z=] [r=24]
    ///     animal= — those (numbers from animals look=true); without it — the strays: kept animals (bred in a pen, let out of
    ///     a trap) out on open ground within r, of a kind some pen near holds. Each is tied, led to its pen (pos= a cell of
    ///     it; else the nearest pen holding its kind), in through the gate, untied there; the gate is shut behind.
    /// After every pass through a gate the animals that stood on its ground before it opened and are off it now are led
    /// back the same way (Doors.cs ThroughDoor → BringBackStrays).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double TieReach = 2.6;        // the bot ties from this near (a player's reach is some 3 m)
        const double LeadSlack = 3.6;       // the animal further behind than this: the bot waits for it
        const double LeadWait = 15;         // seconds an animal is given to come after the bot
        static readonly FieldInfo RopeMinGeneration = typeof(EntityBehaviorRopeTieable).GetField("minGeneration", BindingFlags.NonPublic | BindingFlags.Instance);

        /// <summary>The animals on the closed ground of either side of a gate before it opens.</summary>
        class GateWatch
        {
            public BlockPos Door;
            public List<Entity> Animals = new List<Entity>();
            public List<Ground> Homes = new List<Ground>();
        }

        int leadDepth;                      // leads within leads (one slipped out while the bot led another back): at most two
        int straysLed;                      // strays the bot went after (ThroughDoor: was it taken back out to the near side?)

        static string Named(Entity e) => e.Code.Path + " #" + e.EntityId;

        /// <summary>The kind of animal, the first part of its code: sheep, pig, chicken, tameddeer.</summary>
        static string KindOf(Entity e) => e.Code.Path.Split('-')[0];

        /// <summary>Kept, not wild: bred of kept animals or let out of a trap (Hunting.cs IsWildGame, the other way round).</summary>
        static bool Kept(Entity e) => e.WatchedAttributes.GetInt("generation", 0) > 0 || e.Attributes.GetString("origin", null) == "playerplaced";

        /// <summary>Who stands on the closed ground of either side of the gate (not open country); null when no animal is near.</summary>
        GateWatch WatchGate(BlockPos door)
        {
            var mid = new Vec3d(door.X + 0.5, door.Y, door.Z + 0.5);
            if (sapi.World.GetEntitiesAround(mid, 12, 4, e => IsAnimal(e)).Length == 0) return null;
            BlockPos a, b;
            if (!DoorSides(door, out a, out b)) return null;
            GateWatch w = null;
            foreach (BlockPos side in new[] { a, b })
            {
                Ground g = GroundFrom(side, PenMaxCells);
                if (g == null) continue;
                AnimalsOn(g);
                foreach (Entity e in g.Animals)
                {
                    if (w == null) w = new GateWatch { Door = door.Copy() };
                    w.Animals.Add(e);
                    w.Homes.Add(g);
                }
            }
            return w;
        }

        /// <summary>
        /// After the gate is shut again: those of the watch now off their ground are led back on the rope. A failure is said
        /// (the walk itself goes on: the one it was for is no worse off than before).
        /// </summary>
        IEnumerable<object> BringBackStrays(GateWatch w)
        {
            if (w == null || leadDepth > 1 || bot == null) yield break;
            bool anyMoves = false;
            foreach (Entity e in w.Animals) if (e.Alive && Moves(e)) anyMoves = true;
            if (anyMoves) yield return 1.0;             // one that was in the gateway gets clear of it, in or out
            for (int i = 0; i < w.Animals.Count; i++)
            {
                Entity e = w.Animals[i];
                if (e == null || !e.Alive || InGround(w.Homes[i], e)) continue;
                Progress("the " + Named(e) + " got out through the gate at " + P(w.Door) + ": back on the rope");
                string fail = null;
                straysLed++;
                leadDepth++;
                try
                {
                    IEnumerator<object> go = LeadInto(e, w.Homes[i], w.Door).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!go.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            fail = f.Message;
                            break;
                        }
                        yield return go.Current;
                    }
                }
                finally
                {
                    leadDepth = Math.Max(0, leadDepth - 1);
                }
                if (fail != null) Progress("could not bring the " + Named(e) + " back: " + fail);
                else Progress("the " + Named(e) + " is back in through the gate at " + P(w.Door));
            }
        }

        /// <summary>The cell on the side of the gate that is in the ground, and the one on the other side.</summary>
        bool GateSides(BlockPos gate, Ground home, out BlockPos inside, out BlockPos outside)
        {
            inside = outside = null;
            BlockPos a, b;
            if (!DoorSides(gate, out a, out b)) return false;
            bool ina = home.Has(a) || home.Has(a.DownCopy()) || home.Has(a.UpCopy());
            bool inb = home.Has(b) || home.Has(b.DownCopy()) || home.Has(b.UpCopy());
            if (ina == inb) return false;
            inside = ina ? a : b;
            outside = ina ? b : a;
            return true;
        }

        /// <summary>
        /// The gateway a gate is part of: its own cell and the other wing of a double gate beside it, along the leaf. width —
        /// 1 or 2 blocks; shift — from the middle of the gate's cell to the middle of the whole gateway. A mouflon is 1.15
        /// wide (hitbox): it gets through a double gate only, a pig (0.99) and a hen through either (sandbox 22.10 00:11).
        /// </summary>
        int Gateway(BlockPos gate, BlockPos inside, out Vec3d shift)
        {
            shift = new Vec3d(0, 0, 0);
            bool alongX = inside.X == gate.X;           // the way through runs along z: the leaf (and a second wing) along x
            foreach (int d in new[] { 1, -1 })
            {
                BlockPos w = alongX ? gate.AddCopy(d, 0, 0) : gate.AddCopy(0, 0, d);
                bool opened;
                if (!IsDoor(w, out opened)) continue;
                shift = alongX ? new Vec3d(d * 0.5, 0, 0) : new Vec3d(0, 0, d * 0.5);
                return 2;
            }
            return 1;
        }

        /// <summary>The gate of the ground nearest to `near` with a cell outside it; one whose gateway the animal fits through
        /// (Gateway) before a narrower one.</summary>
        BlockPos GateInto(Ground home, Vec3d near, double width, out BlockPos inside, out BlockPos outside)
        {
            inside = outside = null;
            BlockPos best = null;
            double bd = double.MaxValue;
            foreach (BlockPos g in GatesOf(home))
            {
                BlockPos i, o;
                if (!GateSides(g, home, out i, out o) || DoorForbidden(g, false, false)) continue;
                Vec3d shift;
                double d = Center(o).DistanceTo(near) + (Gateway(g, i, out shift) - 0.02 < width ? 1000 : 0);
                if (d < bd) { bd = d; best = g; inside = i; outside = o; }
            }
            return best;
        }

        /// <summary>A cell of the ground some 4 m in from the gate, straight in, for the bot to lead an animal in to.</summary>
        Vec3d DeepIn(Ground home, BlockPos gate, BlockPos inside)
        {
            double dx = inside.X - gate.X, dz = inside.Z - gate.Z;
            var want = new Vec3d(gate.X + 0.5 + dx * 4, inside.Y, gate.Z + 0.5 + dz * 4);
            var gc = new Vec3d(gate.X + 0.5, inside.Y, gate.Z + 0.5);
            Vec3d best = null;
            double bs = double.MaxValue;
            foreach (BlockPos c in home.List)
            {
                if (!Standable(c)) continue;
                Vec3d v = Center(c);
                double fromGate = HorizDist(v, gc);
                if (fromGate < 1.5) continue;
                double s = HorizDist(v, want) - Math.Min(fromGate, 4) * 0.5;
                if (s < bs) { bs = s; best = v; }
            }
            return best ?? Center(inside);
        }

        /// <summary>
        /// While it is led with no player near: its AI ticks (State Active) and its body steps at 30 a second, as the bot's
        /// own (Body.cs BotPhysics); with a player near the game does both itself.
        /// </summary>
        long KeepLedMoving(Entity e)
        {
            var physics = e.GetBehavior<EntityBehaviorControlledPhysics>();
            var acc = new float[1];
            return sapi.Event.RegisterGameTickListener(dt => MoveCreature(e, physics, acc, dt), 20);
        }

        static readonly Dictionary<long, long> lastStepped = new Dictionary<long, long>();

        /// <summary>One tick of a creature the game is not moving now: its AI on, its body stepped (none of it while a player
        /// tracks it — the game does it then).</summary>
        static void MoveCreature(Entity e, EntityBehaviorControlledPhysics physics, float[] acc, float dt)
        {
            if (!e.Alive) return;
            if (e.State != EnumEntityState.Active) e.State = EnumEntityState.Active;
            if (e.IsTracked != 0 || physics == null) { acc[0] = 0; return; }
            // One body stepped once a tick, however many of the mod's wakers hold it (a fight's, a gate's) — twice, it
            // ran twice as fast. With residents players to the world (AsPlayer.cs) the game moves it and this does nothing.
            long now = e.World.ElapsedMilliseconds;
            lock (lastStepped)
            {
                if (lastStepped.TryGetValue(e.EntityId, out long was) && was == now) return;
                if (lastStepped.Count > 512) lastStepped.Clear();
                lastStepped[e.EntityId] = now;
            }
            const float step = 1f / 30f;
            acc[0] = Math.Min(acc[0] + dt, 0.5f);
            while (acc[0] >= step)
            {
                physics.OnPhysicsTick(step);
                physics.AfterPhysicsTick(step);
                acc[0] -= step;
            }
        }

        /// <summary>
        /// A beast frozen where the bot must step (no player near: the game neither moves it nor lets it be pushed) let move
        /// for a few seconds, so that the bodies push each other as with a player there; then as it was. Sandbox 22.10 00:34:
        /// a mouflon standing still on the doorstep beyond the gate held the bot off it, «could not get through» (e435).
        /// </summary>
        void WakeFor(Entity e, double sec)
        {
            var physics = e.GetBehavior<EntityBehaviorControlledPhysics>();
            var acc = new float[1];
            var id = new long[1];
            EnumEntityState was = e.State;
            double until = Seconds + sec;
            id[0] = sapi.Event.RegisterGameTickListener(dt =>
            {
                if (e.Alive && Seconds < until)
                {
                    MoveCreature(e, physics, acc, dt);
                    return;
                }
                sapi.Event.UnregisterGameTickListener(id[0]);
                if (e.Alive && e.IsTracked == 0 && was != EnumEntityState.Active) e.State = was;
            }, 20);
        }

        /// <summary>The animals within r of a point (a doorstep), any ground.</summary>
        Entity[] AnimalsAt(Vec3d at, double r) => sapi.World.GetEntitiesAround(at, (float)r, 2, e => IsAnimal(e));

        /// <summary>The other wing of a double gate beside this one, with its two sides in the order of from and to.</summary>
        bool OtherWing(BlockPos door, BlockPos from, BlockPos to, out BlockPos wing, out BlockPos wfrom, out BlockPos wto)
        {
            wing = wfrom = wto = null;
            bool alongX = from.X == door.X;             // the way runs along z: a second wing along x
            foreach (int d in new[] { 1, -1 })
            {
                BlockPos w = alongX ? door.AddCopy(d, 0, 0) : door.AddCopy(0, 0, d);
                bool opened;
                BlockPos a, b;
                if (!IsDoor(w, out opened) || !DoorSides(w, out a, out b)) continue;
                bool aFrom = Center(a).DistanceTo(Center(from)) < Center(b).DistanceTo(Center(from));
                wing = w;
                wfrom = aFrom ? a : b;
                wto = aFrom ? b : a;
                return true;
            }
            return false;
        }

        static EntitySelection Aim(Entity e) => new EntitySelection
        {
            Entity = e,
            Position = e.ServerPos.XYZ.Add(0, e.SelectionBox.Y2 / 2, 0),
            HitPosition = new Vec3d(0, e.SelectionBox.Y2 / 2, 0)
        };

        /// <summary>The rope in the right hand onto the animal, as a player's right click with it: the cloth's id, or why not.</summary>
        int TieRope(Entity e)
        {
            ItemSlot hand = bot.RightHandItemSlot;
            var rope = hand.Empty ? null : hand.Itemstack.Collectible as ItemRope;
            if (rope == null) throw new TaskFail("no rope in my hand", "no_item");
            var tie = e.GetBehavior<EntityBehaviorRopeTieable>();
            if (tie == null) throw new TaskFail("the game ties no rope to a " + e.Code.Path);
            FaceTowards(e.ServerPos.XYZ.Add(0, e.SelectionBox.Y2 / 2, 0));
            EnumHandHandling handling = EnumHandHandling.NotHandled;
            rope.OnHeldInteractStart(hand, bot, null, Aim(e), true, ref handling);
            hand.MarkDirty();
            int id = hand.Empty ? 0 : hand.Itemstack.Attributes.GetInt("clothId", 0);
            int[] ids = tie.ClothIds == null ? null : tie.ClothIds.value;
            if (id != 0 && ids != null && Array.IndexOf(ids, id) >= 0) return id;
            if (id != 0) Untie(e, id);
            int gen = e.WatchedAttributes.GetInt("generation", 0);
            int min = RopeMinGeneration == null ? 0 : (int)RopeMinGeneration.GetValue(tie);
            var own = e.GetBehavior<EntityBehaviorOwnable>();
            throw new TaskFail("the rope did not hold on the " + Named(e) + ": "
                + (gen < min ? "too wild for a rope (generation " + gen + ", the game ties from " + min + ")"
                    : own != null && !own.IsOwner(bot) ? "it is someone's own" : "the game did not tie it"));
        }

        /// <summary>The same click on the animal unties it (the game's own untying); with the rope out of the hand, by hand.</summary>
        void Untie(Entity e, int clothId)
        {
            ItemSlot hand = bot?.RightHandItemSlot;
            var rope = hand == null || hand.Empty ? null : hand.Itemstack.Collectible as ItemRope;
            if (rope != null && e.Alive && hand.Itemstack.Attributes.GetInt("clothId", 0) == clothId)
            {
                try
                {
                    EnumHandHandling handling = EnumHandHandling.NotHandled;
                    rope.OnHeldInteractStart(hand, bot, null, Aim(e), true, ref handling);
                    hand.MarkDirty();
                }
                catch (Exception ex)
                {
                    Log("untying the " + Named(e) + ": " + ex.Message);
                }
                if (hand.Empty || hand.Itemstack.Attributes.GetInt("clothId", 0) == 0) return;
            }
            ClothManager cm = sapi.ModLoader.GetModSystem<ClothManager>();
            ClothSystem sys = cm == null ? null : cm.GetClothSystem(clothId);
            if (sys != null)
            {
                e.GetBehavior<EntityBehaviorRopeTieable>()?.Detach(sys);
                cm.UnregisterCloth(clothId);
            }
            var slots = new List<ItemSlot>();
            if (hand != null) slots.Add(hand);
            if (bag != null) for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
            foreach (ItemSlot s in slots)
            {
                if (s.Empty || s.Itemstack.Attributes.GetInt("clothId", 0) != clothId) continue;
                s.Itemstack.Attributes.RemoveAttribute("clothId");
                s.Itemstack.Attributes.RemoveAttribute("ropeHeldByEntityId");
                s.MarkDirty();
            }
        }

        /// <summary>
        /// Walks to a point over open ground with the animal on the rope after it: in short legs, waiting while it is
        /// further behind than LeadSlack, as a player looks back and lets it catch up.
        /// </summary>
        IEnumerable<object> WalkLed(Vec3d target, double near, Entity e)
        {
            double until = Seconds + 120;
            int stalls = 0;
            while (HorizDist(bot.ServerPos.XYZ, target) > near)
            {
                if (!e.Alive) throw new TaskFail("the " + Named(e) + " is gone");
                if (Seconds > until) throw new TaskFail("leading the " + Named(e) + " to " + P(target) + " took too long");
                // A walk ends at its last waypoint, a little off the point: no nearer for a few legs — the rest is a step.
                if (stalls >= 3)
                {
                    if (HorizDist(bot.ServerPos.XYZ, target) <= 2.5) yield break;
                    throw new TaskFail("cannot get to " + P(target) + " with the " + Named(e) + " on the rope (" + N(HorizDist(bot.ServerPos.XYZ, target)) + " m left)");
                }
                double was = HorizDist(bot.ServerPos.XYZ, target);
                if (bot.ServerPos.DistanceTo(e.ServerPos.XYZ) > LeadSlack)
                {
                    double wait = Seconds + LeadWait;
                    while (e.Alive && bot.ServerPos.DistanceTo(e.ServerPos.XYZ) > LeadSlack - 1 && Seconds < wait)
                    {
                        FaceTowards(e.ServerPos.XYZ.Add(0, 0.6, 0));
                        yield return 0.25;
                    }
                    double d = bot.ServerPos.DistanceTo(e.ServerPos.XYZ);
                    if (d > LeadSlack + 1.5) throw new TaskFail("the " + Named(e) + " does not follow me on the rope (" + N(d) + " m behind, at " + P(e.ServerPos.XYZ) + ")");
                }
                IEnumerator<object> go = WalkTo(target, near, 2.5).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!go.MoveNext()) break;
                    }
                    catch (WalkTimedOut)
                    {
                        break;
                    }
                    yield return go.Current;
                }
                if (HorizDist(bot.ServerPos.XYZ, target) > was - 0.3) stalls++;
                else stalls = 0;
            }
        }

        /// <summary>
        /// One animal on the rope back into its ground: up to it, tied, to the gate's doorstep outside, the gate opened, the
        /// bot some 4 m in with it after, untied there, the bot out again and the gate shut. What was in the hand goes back.
        /// </summary>
        IEnumerable<object> LeadInto(Entity e, Ground home, BlockPos gate)
        {
            BlockPos inside = null, outside = null;
            double width = e.CollisionBox == null ? 0.9 : e.CollisionBox.XSize;
            Vec3d shift0;
            if (gate == null || !GateSides(gate, home, out inside, out outside) || Gateway(gate, inside, out shift0) - 0.02 < width)
                gate = GateInto(home, e.ServerPos.XYZ, width, out inside, out outside) ?? gate;
            if (gate == null || inside == null) throw new TaskFail("no gate into the ground of the " + Named(e) + " (" + home.Box + ")");
            if (Gateway(gate, inside, out shift0) - 0.02 < width)
                throw new TaskFail("the " + Named(e) + " is " + N(width) + " wide: it does not get through the gateway at " + P(gate)
                    + " (1 block; a double gate, 2 wide, lets it)");
            ItemSlot hand = bot.RightHandItemSlot;
            string held = hand.Empty ? null : hand.Itemstack.Collectible.Code.ToString();
            if (!Equip(st => st.Collectible is ItemRope))
                throw new TaskFail("I have no rope to lead the " + Named(e) + " back on (" + CarriedText() + ")", "no_item");
            int clothId = 0;
            var ticker = new long[1];
            EnumEntityState was = e.State;
            try
            {
                // Up to it, on its side of any fence (a walk ending «near» it stopped behind the gate from it, sandbox 22.10
                // 09:17) — or right at it: one squeezed into the shut gate's own cell is reached across the leaf, as a player
                // reaches it (sandbox 09:52); it may walk meanwhile.
                for (int tries = 0; bot.ServerPos.DistanceTo(e.ServerPos.XYZ) > TieReach
                    || (!BodyPassesStraight(bot.ServerPos.XYZ, e.ServerPos.XYZ) && bot.ServerPos.DistanceTo(e.ServerPos.XYZ) > 1.6); tries++)
                {
                    if (!e.Alive) throw new TaskFail("the " + Named(e) + " is gone");
                    if (tries >= 3) throw new TaskFail("could not get up to the " + Named(e) + " (" + N(bot.ServerPos.DistanceTo(e.ServerPos.XYZ)) + " m off)");
                    foreach (object s in WalkTo(e.ServerPos.XYZ, 1.5)) yield return s;
                }
                PlayAnim("interactstatic");
                yield return 0.35;
                StopAnim("interactstatic");
                clothId = TieRope(e);
                ticker[0] = KeepLedMoving(e);
                Progress("the " + Named(e) + " on the rope: to the gate at " + P(gate));
                foreach (object s in HoldingDoors(LeadThroughGate(e, home, gate, inside, outside, clothId, () => LetGo(e, ticker, was)))) yield return s;
                clothId = 0;                            // untied in there
            }
            finally
            {
                if (clothId != 0 && bot != null) Untie(e, clothId);
                LetGo(e, ticker, was);
                if (bot != null && held != null && (hand.Empty || hand.Itemstack.Collectible.Code.ToString() != held))
                    Equip(st => st.Collectible.Code.ToString() == held);
            }
        }

        /// <summary>No more of the mod moving it: as the game has it again (frozen with no player near). Sandbox 22.10 09:21:
        /// untied but still moved while the bot walked out, a mouflon wandered off and up the stone wall by the gate.</summary>
        void LetGo(Entity e, long[] ticker, EnumEntityState was)
        {
            if (ticker[0] != 0) sapi.Event.UnregisterGameTickListener(ticker[0]);
            ticker[0] = 0;
            if (e.Alive && was != EnumEntityState.Active && e.IsTracked == 0) e.State = was;
        }

        /// <summary>
        /// The animal walks straight at whoever holds the rope (AiTaskFollowLeadHolder: WalkTowards, no path search), so it
        /// gets through a gateway only lined up with it: the bot comes up to the gate along its axis from a few cells out,
        /// in short straight steps with the animal after (MarchLed), opens it, and goes on straight in some 4 m. Sandbox
        /// 22.10 00:09: led to the doorstep from the side, the mouflon stood diagonally off the gateway and walked into the
        /// wall beside it. One that does not come in is tried once more from the axis, a beast frozen in the gateway (no
        /// player near) let move then, so that bodies push each other as with a player there.
        /// </summary>
        IEnumerable<object> LeadThroughGate(Entity e, Ground home, BlockPos gate, BlockPos inside, BlockPos outside, int clothId, Action letGo)
        {
            Block gb = sapi.World.BlockAccessor.GetBlock(gate);
            var dc = new Vec3d(gate.X + 0.5, gate.Y + 0.5, gate.Z + 0.5);
            Vec3d shift;
            Gateway(gate, inside, out shift);
            Vec3d fc = Center(outside).Add(shift), tc = Center(inside).Add(shift), mid = new Vec3d(gate.X + 0.5, gate.Y, gate.Z + 0.5).Add(shift);
            int ox = outside.X - gate.X, oz = outside.Z - gate.Z;
            Vec3d approach = fc;
            for (int k = 4; k >= 1; k--)
            {
                var c = new BlockPos(outside.X + ox * k, outside.Y, outside.Z + oz * k, 0);
                if (!Standable(c) && Standable(c.DownCopy())) c = c.DownCopy();
                else if (!Standable(c) && Standable(c.UpCopy())) c = c.UpCopy();
                if (Standable(c) && BodyPassesStraight(Center(c).Add(shift), fc)) { approach = Center(c).Add(shift); break; }
            }
            Vec3d deep = DeepIn(home, gate, inside).Add(shift);
            if (!home.Has(FeetCell(deep)) && !home.Has(FeetCell(deep).DownCopy())) deep = DeepIn(home, gate, inside);
            var ok = new bool[1];
            GateWatch watch = null;
            var woken = new List<Entity>();
            var wakeTicks = new List<long>();
            var wakeWas = new List<EnumEntityState>();
            bool inNow = false, opened;
            try
            {
                for (int attempt = 1; attempt <= 2 && !inNow; attempt++)
                {
                    foreach (object s in WalkLed(approach, 1.0, e)) yield return s;
                    foreach (object s in MarchLed(fc, e, null)) yield return s;
                    if (watch == null)
                    {
                        // The others in there, before it opens: one that slips out meanwhile goes back too.
                        watch = WatchGate(gate) ?? new GateWatch { Door = gate.Copy() };
                        int k = watch.Animals.IndexOf(e);
                        if (k >= 0) { watch.Animals.RemoveAt(k); watch.Homes.RemoveAt(k); }
                    }
                    // Once more: a beast frozen in the gateway may have stood in its way — it is let move this time (a woken
                    // one wanders as with a player near: pushed by the bodies, it climbed the stone wall beside the gate in the
                    // sandbox, 22.10 00:30 — so not at the first try).
                    if (attempt == 2)
                    {
                        foreach (Entity a in AnimalsInGateway(gate, PenExitClear))
                        {
                            if (a == e || Moves(a) || woken.Contains(a)) continue;
                            woken.Add(a);
                            wakeWas.Add(a.State);
                            wakeTicks.Add(KeepLedMoving(a));
                        }
                    }
                    if (!IsDoor(gate, out opened) || !opened)
                    {
                        FaceTowards(dc);
                        PlayAnim("interactstatic");
                        yield return 0.35;
                        StopAnim("interactstatic");
                        SetDoor(gate, true);
                        OweDoor(gate);          // shut behind the beast; if the lead breaks off, later (DoorDebt.cs)
                        yield return 0.35;
                    }
                    bool alongX;
                    double lane = DoorLane(gate, fc, tc, out alongX);
                    Vec3d lfc = fc, lmid = mid, ltc = tc;
                    if (Math.Abs(lane - 0.5) > 0.01)
                    {
                        lfc = InLane(fc, gate, lane, alongX);
                        lmid = InLane(mid, gate, lane, alongX);
                        ltc = InLane(tc, gate, lane, alongX);
                        foreach (object s in StepTo(lfc, 0.1, 2, ok)) yield return s;
                    }
                    foreach (object s in MarchLed(lmid, e, home)) yield return s;
                    foreach (object s in MarchLed(ltc, e, home)) yield return s;
                    foreach (object s in MarchLed(deep, e, home)) yield return s;
                    // It comes after the holder once more than 2 m off.
                    double until = Seconds + LeadWait;
                    while (e.Alive && Seconds < until && !(InGround(home, e) && HorizDist(e.ServerPos.XYZ, mid) > 1.3))
                    {
                        FaceTowards(e.ServerPos.XYZ.Add(0, 0.6, 0));
                        yield return 0.25;
                    }
                    inNow = e.Alive && InGround(home, e);
                    if (inNow || attempt == 2) break;
                    // Not in: back out to the doorstep, the gate shut, and once more from straight in front of it.
                    Progress("the " + Named(e) + " did not come in after me (at " + P(e.ServerPos.XYZ) + "): once more, from straight in front of the gate");
                    foreach (object s in MarchLed(ltc, e, null)) yield return s;
                    foreach (object s in StepAcross(lmid, 0.15, ok)) yield return s;
                    foreach (object s in StepAcross(lfc, 0.2, ok)) yield return s;
                    if (!InColumn(bot.ServerPos.XYZ, gate) && !home.Has(FeetCell(bot.ServerPos.XYZ)) && IsDoor(gate, out opened) && opened)
                    {
                        FaceTowards(dc);
                        PlayAnim("interactstatic");
                        yield return 0.3;
                        StopAnim("interactstatic");
                        SetDoor(gate, false);
                    }
                }
                FaceTowards(e.ServerPos.XYZ.Add(0, 0.6, 0));
                PlayAnim("interactstatic");
                yield return 0.35;
                StopAnim("interactstatic");
            }
            finally
            {
                foreach (long t in wakeTicks) sapi.Event.UnregisterGameTickListener(t);
                for (int i = 0; i < woken.Count; i++)
                    if (woken[i].Alive && woken[i].IsTracked == 0 && wakeWas[i] != EnumEntityState.Active) woken[i].State = wakeWas[i];
            }
            Untie(e, clothId);
            letGo();
            // Out again straight, by the wing of the gateway clear of animals, the gate shut behind; the one just led in is
            // watched like the rest. A beast standing still (no player near) is a wall to the body: the one just led in stood
            // between the bot and the gate, and the walk out met it, «caught», the gate shut on the bot (sandbox 22.10 09:31).
            if (inNow)
            {
                watch.Animals.Add(e);
                watch.Homes.Add(home);
            }
            int ix = inside.X - gate.X, iz = inside.Z - gate.Z;
            var wings = new List<BlockPos> { gate };
            BlockPos ow, owf, owt;
            if (OtherWing(gate, outside, inside, out ow, out owf, out owt)) wings.Add(ow);
            BlockPos col = gate;
            double clearest = -1;
            foreach (BlockPos w in wings)
            {
                double d = 99;
                foreach (Entity a in AnimalsAt(Center(w), 3))
                    d = Math.Min(d, Math.Min(HorizDist(a.ServerPos.XYZ, Center(w)), HorizDist(a.ServerPos.XYZ, Center(w.AddCopy(ix, 0, iz)))));
                if (d > clearest) { clearest = d; col = w; }
            }
            Vec3d xi = Center(new BlockPos(col.X + ix, inside.Y, col.Z + iz, 0)), xm = Center(col), xo = Center(new BlockPos(col.X - ix, outside.Y, col.Z - iz, 0));
            foreach (Entity a in AnimalsAt(xi, 0.9)) if (!Moves(a)) WakeFor(a, 5);
            foreach (Entity a in AnimalsAt(xm, 0.9)) if (!Moves(a)) WakeFor(a, 5);
            foreach (object s in MarchLed(xi, null, null)) yield return s;
            foreach (object s in StepAcross(xm, 0.15, ok)) yield return s;
            foreach (object s in StepAcross(xo, 0.2, ok)) yield return s;
            bool outNow = !InColumn(bot.ServerPos.XYZ, gate) && !(home.Has(FeetCell(bot.ServerPos.XYZ)) || home.Has(FeetCell(bot.ServerPos.XYZ).DownCopy()));
            FaceTowards(dc);
            yield return 0.25;
            if (outNow && IsDoor(gate, out opened) && opened)
            {
                PlayAnim("interactstatic");
                yield return 0.3;
                StopAnim("interactstatic");
                SetDoor(gate, false);
            }
            yield return 0.2;
            if (!outNow)
                throw new TaskFail("could not get back out through the " + gb.Code.ToShortString() + " at " + P(gate) + " (it stands open; I am in at " + P(bot.ServerPos.XYZ) + ")");
            // Any of the others that got out meanwhile — before saying that this one did not come in.
            foreach (object s in BringBackStrays(watch)) yield return s;
            if (!inNow) throw new TaskFail("the " + Named(e) + " did not come in after me through the gate at " + P(gate) + " (it is at " + P(e.ServerPos.XYZ) + ")");
        }

        /// <summary>
        /// Straight to a point in steps of a metre (up a sill with a jump, StepAcross), after each one waiting while the
        /// animal on the rope is more than 2.4 m behind — none needed once it is on `home`'s ground.
        /// </summary>
        IEnumerable<object> MarchLed(Vec3d to, Entity e, Ground home)
        {
            var ok = new bool[1];
            for (int i = 0; i < 24 && HorizDist(bot.ServerPos.XYZ, to) > 0.2; i++)
            {
                Vec3d at = bot.ServerPos.XYZ;
                double left = HorizDist(at, to), step = Math.Min(1.0, left);
                var next = new Vec3d(at.X + (to.X - at.X) * step / left, to.Y, at.Z + (to.Z - at.Z) * step / left);
                foreach (object s in StepAcross(next, 0.15, ok)) yield return s;
                double wait = Seconds + 8;
                while (e != null && e.Alive && Seconds < wait && bot.ServerPos.DistanceTo(e.ServerPos.XYZ) > 2.4 && !(home != null && InGround(home, e)))
                    yield return 0.25;
                if (!ok[0] && HorizDist(bot.ServerPos.XYZ, at) < 0.1) break;      // caught on something: no further this way
            }
        }

        /// <summary>The nearest pen (closed ground with animals) holding one of its kind, not the ground it stands on.</summary>
        Ground PenFor(Entity e, List<Ground> pens)
        {
            string kind = KindOf(e);
            Ground best = null;
            double bd = double.MaxValue;
            foreach (Ground g in pens)
            {
                if (InGround(g, e)) continue;
                bool holds = false;
                foreach (Entity a in g.Animals) if (a != e && KindOf(a) == kind) { holds = true; break; }
                if (!holds) continue;
                double d = HorizDist(e.ServerPos.XYZ, new Vec3d((g.X1 + g.X2 + 1) / 2.0, e.ServerPos.Y, (g.Z1 + g.Z2 + 1) / 2.0));
                if (d < bd) { bd = d; best = g; }
            }
            return best;
        }

        /// <summary>lead: animals named, or the strays about, each back into its pen on the rope (see the class above).</summary>
        IEnumerable<object> LeadSkill(JObject o)
        {
            NeedBot();
            int r = Math.Max(4, Math.Min(48, (int?)o["r"] ?? 24));
            long[] chosen = ChosenAnimals(o["animal"]);
            Ground into = null;
            if (o["pos"] != null || o["x"] != null)
            {
                Vec3d v = TargetOf(o);
                into = GroundFrom(FeetCell(v), PenMaxCells);
                if (into == null) throw new TaskFail("no closed ground (a pen) at " + P(v) + ": it goes on into open country");
            }
            var free = new List<Entity>();
            List<Ground> pens = PensAround(bot.ServerPos.XYZ, r + 16, free);
            var todo = new List<Entity>();
            var notes = new List<string>();
            if (chosen != null)
            {
                foreach (long id in chosen)
                {
                    Entity e = sapi.World.GetEntityById(id);
                    if (e == null || !e.Alive) notes.Add("#" + id + " is not here alive");
                    else if (!IsAnimal(e)) notes.Add("#" + id + " (" + e.Code.Path + ") is no animal of a pen");
                    else if (e.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 64) notes.Add(Named(e) + " is " + (int)e.ServerPos.DistanceTo(bot.ServerPos.XYZ) + " m off");
                    else todo.Add(e);
                }
            }
            else
            {
                foreach (Entity e in free)
                    if (Kept(e) && e.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= r && (into != null || PenFor(e, pens) != null)) todo.Add(e);
                if (todo.Count == 0)
                {
                    job.Status = "no strays within " + r + " m: every kept animal near is in a closed ground"
                        + (free.Count > 0 ? " (out on open ground, not kept or with no pen of their kind near: " + AnimalsText(free) + ")" : "");
                    yield break;
                }
            }
            var led = new List<string>();
            foreach (Entity e in todo)
            {
                Ground home = into ?? PenFor(e, pens);
                if (home == null) { notes.Add(Named(e) + ": no pen near holds its kind (pos= a cell of the pen)"); continue; }
                if (InGround(home, e)) { notes.Add(Named(e) + " is in there already"); continue; }
                string fail = null;
                leadDepth++;
                try
                {
                    IEnumerator<object> go = LeadInto(e, home, null).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!go.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            fail = f.Message;
                            break;
                        }
                        yield return go.Current;
                    }
                }
                finally
                {
                    leadDepth = Math.Max(0, leadDepth - 1);
                }
                if (fail == null) led.Add(Named(e) + " into " + home.Box);
                else notes.Add(Named(e) + ": " + fail);
            }
            string text = (led.Count > 0 ? "led back on the rope: " + string.Join("; ", led) : "led none back")
                + (notes.Count > 0 ? "; " + string.Join("; ", notes) : "");
            if (led.Count == 0 && notes.Count > 0) throw new TaskFail(text);
            job.Status = text;
        }
    }
}
