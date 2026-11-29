using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Feeding animals as a careful farmer does: a trough is filled from outside the pen, over its edge or through
    /// a gap in the wall, and a walk goes round a pen with animals in it while it can.
    ///
    /// A pen is ground closed all round (fences, walls two blocks high, gates and doors) with living animals in it:
    /// the ground an animal can walk over from where it stands (steps up to a block, any drop) without passing a
    /// door or gate, no more than PenMaxCells of it. A pen's gates are walls to the path search, so a walk takes another
    /// way when there is one; when the way is only through the pen (the work is in it), the bot opens the gate, goes
    /// through and shuts it at once behind, as a farmer does (21.10, e435), and leads back on the rope any
    /// animal that slipped out (Rope.cs). gates=false in the order keeps pen gates shut. It never stands in a pen to feed.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int PenMaxCells = 1024;
        // A pen is small (the farm's are 6 to 36 cells). A bigger fenced ground with animals is a yard or a pasture (hens
        // roaming between the farm and the house): its gates are ordinary ones to a walk. Either way the gate is opened as a
        // farmer opens it (WaitGateClear) and shut at once behind, so none slips out — out of the yard, into the garden
        // (10.10); one that does goes back on the rope (Rope.cs).
        const int PenSmallCells = 100;
        const double YardGateClear = 5;
        const double GateWaitMoving = 8;
        const double PenExitClear = 1.6;

        /// <summary>Cells one can stand in, reached from one cell; the animals found standing in them.</summary>
        class Ground
        {
            public HashSet<long> Cells = new HashSet<long>();
            public List<BlockPos> List = new List<BlockPos>();
            public int X1 = int.MaxValue, X2 = int.MinValue, Y1 = int.MaxValue, Y2 = int.MinValue, Z1 = int.MaxValue, Z2 = int.MinValue;
            public List<Entity> Animals = new List<Entity>();

            public void Add(BlockPos p)
            {
                if (!Cells.Add(Key(p))) return;
                List.Add(p.Copy());
                X1 = Math.Min(X1, p.X); X2 = Math.Max(X2, p.X);
                Y1 = Math.Min(Y1, p.Y); Y2 = Math.Max(Y2, p.Y);
                Z1 = Math.Min(Z1, p.Z); Z2 = Math.Max(Z2, p.Z);
            }

            public bool Has(BlockPos p) => Cells.Contains(Key(p));

            public string Box => Cells.Count + " cells, x " + X1 + ".." + X2 + ", z " + Z1 + ".." + Z2;
        }

        static bool IsDoorBlock(Block b) => b is BlockBaseDoor || b.HasBehavior<BlockBehaviorDoor>();

        /// <summary>The top of what one collides with in the cell: 0 for nothing, 1 for a block, 1.5 for a fence.</summary>
        double TopOf(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Cuboidf[] boxes = ba.GetBlock(p).GetCollisionBoxes(ba, p);
            double top = 0;
            if (boxes != null) foreach (Cuboidf c in boxes) if (c != null) top = Math.Max(top, c.Y2);
            return top;
        }

        /// <summary>
        /// Whether one can stand in cell c: it is clear and no door, the floor below holds and is no taller than a
        /// block (on a fence or into a fence's upper half one cannot stand). feetY is where the feet are.
        /// </summary>
        bool StandIn(BlockPos c, out double feetY)
        {
            feetY = 0;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (!Free(c) || IsDoorBlock(ba.GetBlock(c))) return false;
            BlockPos below = c.DownCopy();
            if (IsDoorBlock(ba.GetBlock(below))) return false;
            double top = TopOf(below);
            if (top <= 0 || top > 1.01) return false;
            feetY = below.Y + top;
            return true;
        }

        /// <summary>
        /// Where an animal standing in c (feet at h) gets to by one step towards f: up onto what fills the next
        /// cell if that is no more than a block above its feet, level, or down through clear cells. Null: no way.
        /// </summary>
        BlockPos StepFrom(BlockPos c, double h, BlockFacing f, out double hn)
        {
            hn = 0;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos n = c.AddCopy(f);
            if (!Free(n))
            {
                BlockPos up = n.UpCopy();
                if (StandIn(up, out hn) && hn - h <= 1.01) return up;
                return null;
            }
            if (StandIn(n, out hn)) return hn - h <= 1.01 ? n : null;
            BlockPos d = n.Copy();
            for (int i = 0; i < 3; i++)
            {
                if (!Free(d) || IsDoorBlock(ba.GetBlock(d))) return null;
                d.Y--;
                if (StandIn(d, out hn)) return d;
            }
            return null;
        }

        // Cells found to belong to open country (ground that goes on past PenMaxCells): no flooding from them again.
        HashSet<long> openCells = new HashSet<long>();
        double openCellsUntil;

        /// <summary>
        /// The ground an animal can walk over from cell `start` without passing a door or gate. Null when it goes on
        /// past `max` cells or into unloaded land: open country, no pen.
        /// </summary>
        Ground GroundFrom(BlockPos start, int max)
        {
            if (Seconds > openCellsUntil)
            {
                openCells.Clear();
                openCellsUntil = Seconds + 10;
            }
            IBlockAccessor ba = sapi.World.BlockAccessor;
            double h;
            BlockPos s = start.Copy();
            if (!StandIn(s, out h))
            {
                s.Y--;
                if (!StandIn(s, out h))
                {
                    s.Y += 2;
                    if (!StandIn(s, out h)) return null;
                }
            }
            if (openCells.Contains(Key(s))) return null;
            var g = new Ground();
            var heights = new Dictionary<long, double>();
            var todo = new Queue<BlockPos>();
            g.Add(s);
            heights[Key(s)] = h;
            todo.Enqueue(s);
            bool open = false;
            while (todo.Count > 0 && !open)
            {
                BlockPos c = todo.Dequeue();
                double hc = heights[Key(c)];
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos side = c.AddCopy(f);
                    if (ba.GetChunkAtBlockPos(side) == null) { open = true; break; }
                    double hn;
                    BlockPos n = StepFrom(c, hc, f, out hn);
                    if (n == null) continue;
                    long k = Key(n);
                    if (g.Cells.Contains(k)) continue;
                    if (openCells.Contains(k) || g.Cells.Count >= max) { open = true; break; }
                    g.Add(n);
                    heights[k] = hn;
                    todo.Enqueue(n);
                }
            }
            if (!open) return g;
            foreach (long k in g.Cells) openCells.Add(k);
            return null;
        }

        readonly Dictionary<string, CreatureDiet> diets = new Dictionary<string, CreatureDiet>();

        /// <summary>What a creature eats (creatureDiet of its type), or null for creatures that eat from no trough.</summary>
        CreatureDiet DietOf(Entity e)
        {
            if (e == null || e.Code == null) return null;
            string code = e.Code.ToShortString();
            CreatureDiet d;
            if (diets.TryGetValue(code, out d)) return d;
            JsonObject a = e.Properties == null ? null : e.Properties.Attributes;
            d = a == null || !a["creatureDiet"].Exists ? null : a["creatureDiet"].AsObject<CreatureDiet>(null);
            diets[code] = d;
            return d;
        }

        /// <summary>A living creature that eats from troughs (not a player, not a bot).</summary>
        bool IsAnimal(Entity e) => e != null && e.Alive && e is EntityAgent && !(e is EntityPlayer) && !(e is EntityPlayerBot) && DietOf(e) != null;

        bool InGround(Ground g, Entity e)
        {
            BlockPos c = FeetCell(e.ServerPos.XYZ);
            return g.Has(c) || g.Has(c.DownCopy()) || g.Has(c.UpCopy());
        }

        /// <summary>Fills g.Animals with the animals standing on that ground.</summary>
        void AnimalsOn(Ground g)
        {
            g.Animals.Clear();
            var mid = new Vec3d((g.X1 + g.X2 + 1) / 2.0, (g.Y1 + g.Y2 + 1) / 2.0, (g.Z1 + g.Z2 + 1) / 2.0);
            float hr = (float)(Math.Sqrt(Sq(g.X2 - g.X1 + 1) + Sq(g.Z2 - g.Z1 + 1)) / 2 + 2);
            float vr = (float)((g.Y2 - g.Y1) / 2.0 + 3);
            foreach (Entity e in sapi.World.GetEntitiesAround(mid, hr, vr, en => IsAnimal(en)))
            {
                if (InGround(g, e)) g.Animals.Add(e);
            }
        }

        /// <summary>The pens around a point (closed ground with animals in it); animals that roam free go to `free`.</summary>
        List<Ground> PensAround(Vec3d around, double r, List<Entity> free)
        {
            var pens = new List<Ground>();
            foreach (Entity e in sapi.World.GetEntitiesAround(around, (float)r, (float)Math.Max(4, r / 2), en => IsAnimal(en)))
            {
                Ground home = null;
                foreach (Ground g in pens)
                {
                    if (InGround(g, e)) { home = g; break; }
                }
                if (home == null)
                {
                    home = GroundFrom(FeetCell(e.ServerPos.XYZ), PenMaxCells);
                    if (home == null)
                    {
                        if (free != null) free.Add(e);
                        continue;
                    }
                    pens.Add(home);
                }
                home.Animals.Add(e);
            }
            return pens;
        }

        static string AnimalsText(List<Entity> list)
        {
            var counts = new Dictionary<string, int>();
            var order = new List<string>();
            foreach (Entity e in list)
            {
                string k = e.Code.Path;
                int n;
                if (!counts.TryGetValue(k, out n)) order.Add(k);
                counts[k] = n + 1;
            }
            var sb = new StringBuilder();
            foreach (string k in order)
            {
                if (sb.Length > 0) sb.Append(", ");
                sb.Append(k).Append(" x").Append(counts[k]);
            }
            return sb.ToString();
        }

        /// <summary>What a player sees of an animal when looking at it (its info text): its generation, weight, milk, name,
        /// and for a female her litter.</summary>
        class Beast
        {
            public bool Breeding;       // a female eating towards a litter now (only then does she eat from troughs)
            public int PortionsWanted;  // portions she still needs for it
            public bool Thin;           // weight below good
            public string Text;
        }

        /// <summary>
        /// The animal as its info text shows it. Females with "multiply" eat only towards a litter: not pregnant, the rest
        /// after the last one over, fewer portions eaten than the litter takes. Males and the young eat whenever there is
        /// food. Weight (harsh winters) falls only in frost after months without a meal and comes back with meals.
        /// </summary>
        Beast LookAt(Entity e)
        {
            var b = new Beast();
            // Its generation first, as the game's info text shows it (Entity.GetInfoText «Generation: N»; 0 — born wild or
            // caught): 21.10 19:40 (e425) Аве was to keep the one male of the latest generation and could not tell them apart.
            var sb = new StringBuilder(e.Code.Path).Append(": generation ").Append(e.WatchedAttributes.GetInt("generation", 0));
            IGameCalendar cal = sapi.World.Calendar;
            if (e.GetBehavior<EntityBehaviorHarvestable>() != null)
            {
                float w = e.WatchedAttributes.GetFloat("animalWeight", 1f);
                b.Thin = w < 0.95f;
                sb.Append(", weight ").Append(w >= 0.95f ? "good" : w >= 0.75f ? "ok" : w >= 0.5f ? "low" : "starving").Append(" (").Append(N(w)).Append(')');
            }
            double last = e.WatchedAttributes.GetDouble("lastMealEatenTotalHours", -9999);
            if (last > 0) sb.Append(", last meal ").Append(N((cal.TotalHours - last) / cal.HoursPerDay)).Append(" days ago");
            var m = e.GetBehavior<EntityBehaviorMultiply>();
            if (m != null)
            {
                ITreeAttribute hunger = e.WatchedAttributes.GetTreeAttribute("hunger");
                float eaten = hunger == null ? 0 : hunger.GetFloat("saturation", 0);
                if (m.IsPregnant)
                {
                    sb.Append(", pregnant, day ").Append(N(cal.TotalDays - m.TotalDaysPregnancyStart)).Append(" of ").Append(N(m.PregnancyDays));
                }
                else if (m.TotalDaysCooldownUntil > cal.TotalDays)
                {
                    sb.Append(", rests after a litter ").Append(N(m.TotalDaysCooldownUntil - cal.TotalDays)).Append(" more days");
                }
                else
                {
                    sb.Append(", ate ").Append(N(eaten)).Append('/').Append(N(m.PortionsEatenForMultiply)).Append(" portions towards a litter");
                    if (m.ShouldEat)
                    {
                        b.Breeding = true;
                        b.PortionsWanted = (int)Math.Ceiling(m.PortionsEatenForMultiply - eaten);
                    }
                    else if (eaten >= m.PortionsEatenForMultiply) sb.Append(" (has eaten enough, needs a male near)");
                }
            }
            // Milk and a name tag, in the game's own words (EntityBehaviorMilkable.GetInfoText; a tag a player gave).
            var milk = e.GetBehavior<EntityBehaviorMilkable>();
            if (milk != null)
            {
                try
                {
                    var mt = new StringBuilder();
                    milk.GetInfoText(mt);
                    string line = mt.ToString().Trim().Replace("\r", "").Replace("\n", "; ").TrimEnd('.');
                    if (line.Length > 0) sb.Append(", ").Append(line);
                }
                catch (Exception) { }
            }
            string tag = e.GetBehavior<EntityBehaviorNameTag>()?.DisplayName;
            if (!string.IsNullOrEmpty(tag)) sb.Append(", named «").Append(tag).Append('»');
            b.Text = sb.ToString();
            return b;
        }

        /// <summary>Doors and gates of the pen ground (open ones are worth a word: the animals can walk out).</summary>
        List<BlockPos> GatesOf(Ground g)
        {
            var found = new List<BlockPos>();
            var seen = new HashSet<long>();
            IBlockAccessor ba = sapi.World.BlockAccessor;
            foreach (BlockPos c in g.List)
            {
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = c.AddCopy(f);
                    bool opened;
                    if (!seen.Add(Key(n))) continue;
                    if (IsDoor(n, out opened)) found.Add(n);
                }
            }
            return found;
        }

        // ---- gates of pens stay shut ----

        readonly Dictionary<long, double> penCheckedUntil = new Dictionary<long, double>();
        readonly Dictionary<long, string> penWhy = new Dictionary<long, string>();
        string lastPenGate;
        double lastPenGateAt = -100;

        /// <summary>Why the door or gate at p must stay shut (a pen with animals on one side of it), or null.</summary>
        string PenGate(BlockPos door)
        {
            long k = Key(door);
            double until;
            string why;
            if (penCheckedUntil.TryGetValue(k, out until) && Seconds < until && penWhy.TryGetValue(k, out why)) return why;
            why = null;
            var pens = new Ground[2];
            var mid = new Vec3d(door.X + 0.5, door.Y, door.Z + 0.5);
            BlockPos a, b;
            if (sapi.World.GetEntitiesAround(mid, 34, 8, e => IsAnimal(e)).Length > 0 && DoorSides(door, out a, out b))
            {
                BlockPos[] sides = { a, b };
                for (int i = 0; i < 2; i++)
                {
                    Ground g = GroundFrom(sides[i], PenMaxCells);
                    if (g == null) continue;
                    AnimalsOn(g);
                    if (g.Animals.Count == 0 || g.Cells.Count > PenSmallCells) continue;     // no animals, or a yard
                    pens[i] = g;
                    if (why == null)
                        why = "the " + sapi.World.BlockAccessor.GetBlock(door).Code.ToShortString() + " at " + P(door) + " shuts in "
                            + AnimalsText(g.Animals) + " (" + g.Box + ")";
                }
            }
            penCheckedUntil[k] = Seconds + 10;
            penWhy[k] = why;
            penSides[k] = pens;
            return why;
        }

        // The pens on either side of a door, as PenGate found them (null: no pen that side).
        readonly Dictionary<long, Ground[]> penSides = new Dictionary<long, Ground[]>();

        /// <summary>
        /// The bot stands in the pen on one side of this door and the other side is no pen with animals: it may go out,
        /// as a farmer leaves a pen, once no animal is right by the door (WaitGateClear). 14.10 21:04 Аве was shut in the
        /// barn with a piglet that had got in: the barn was «a pen» and its door stayed shut, from inside too, until
        /// the player opened the gates himself. Into a pen the bot still does not go.
        /// </summary>
        bool LeavingPen(BlockPos door)
        {
            Ground[] pens;
            if (bot == null || PenGate(door) == null || !penSides.TryGetValue(Key(door), out pens)) return false;
            BlockPos feet = FeetCell(bot.ServerPos.XYZ);
            for (int i = 0; i < 2; i++)
            {
                Ground g = pens[i];
                if (g != null && (g.Has(feet) || g.Has(feet.DownCopy()))) return pens[1 - i] == null;
            }
            return false;
        }

        /// <summary>A pen's door or gate a walk goes round while it can: a wall to the path search, taken only when no other
        /// way will do (Doors.cs FindDoorWay). Not with gates=true in the order, nor in a hunt of the village's own animals
        /// named one by one (hunt animal=…): those go through it as through any gate.</summary>
        bool PenGateShut(BlockPos p, bool note = true)
        {
            JObject args = job == null ? null : job.Args;
            if (args != null && ((bool?)args["gates"] ?? false)) return false;
            if (args != null && args["animal"] != null && job.Verb == "hunt") return false;
            string why = PenGate(p);
            if (why == null || LeavingPen(p)) return false;
            if (note)
            {
                lastPenGate = why;
                lastPenGateAt = Seconds;
            }
            return true;
        }

        /// <summary>gates=false in the order: pen gates are not opened at all, even when the only way is through one.</summary>
        bool PenGatesKeptShut()
        {
            JObject args = job == null ? null : job.Args;
            string g = args == null || args["gates"] == null ? null : (string)args["gates"];
            return g != null && g.Equals("false", StringComparison.OrdinalIgnoreCase);
        }

        /// <summary>A creature the game moves now: its AI thinks only while a player is near (State Active), its body moves
        /// only while a player tracks it (IsTracked) — with nobody near it stands where it is, frozen.</summary>
        static bool Moves(Entity e) => e.State == EnumEntityState.Active && e.IsTracked != 0;

        /// <summary>
        /// Before opening a door or gate, as a farmer opens it (21.10, e435: «Аве должна самостоятельно уметь
        /// открывать и закрывать калитку с муфлонами»): animals about the gate are no reason to wait — open, through, shut at
        /// once behind (ThroughDoor). Only one right in the gateway (within PenExitClear) that walks about is given a few
        /// seconds (GateWaitMoving) to step off it; one that stands still with no player near (Moves) is not waited for at
        /// all — the body goes past it, as bodies go through each other in this game. One that slips out goes back on the rope
        /// (Rope.cs). 21.10 22:33–23:07 Аве waited 20 minutes at the mouflons' gate and 70 s at the pigs' (a sow frozen by
        /// the gateway, the player not in the game), then failed «stood right in it … would slip through» — and was given the
        /// same order again. gates=true in the order skips it.
        /// </summary>
        IEnumerable<object> WaitGateClear(BlockPos door)
        {
            double until = Seconds + GateWaitMoving;
            bool said = false;
            while (true)
            {
                List<Entity> near = AnimalsInGateway(door, PenExitClear);
                if (near.Count == 0) yield break;
                List<Entity> moving = near.FindAll(e => Moves(e));
                if (moving.Count == 0 || Seconds > until)
                {
                    Progress("through the gate at " + P(door) + " past " + AnimalsText(near) + (moving.Count == 0 ? " standing still by it" : " right in it")
                        + ", shut at once behind me (one that slips out goes back on the rope)");
                    yield break;
                }
                if (!said)
                {
                    Progress("a moment by the gate at " + P(door) + " till " + AnimalsText(moving) + " step off it");
                    said = true;
                }
                yield return 0.5;
            }
        }

        /// <summary>The animals within `clear` of the gate that could get through it when open (on the ground of either side,
        /// not behind another fence); none with gates=true.</summary>
        List<Entity> AnimalsInGateway(BlockPos door, double clear)
        {
            var by = new List<Entity>();
            JObject args = job == null ? null : job.Args;
            if (args != null && ((bool?)args["gates"] ?? false)) return by;
            var mid = new Vec3d(door.X + 0.5, door.Y, door.Z + 0.5);
            Entity[] near = sapi.World.GetEntitiesAround(mid, (float)clear, 3, e => IsAnimal(e));
            if (near.Length == 0) return by;
            BlockPos a, b;
            if (!DoorSides(door, out a, out b)) return by;
            foreach (BlockPos side in new[] { a, b })
            {
                Ground g = GroundFrom(side, PenMaxCells);
                if (g == null) continue;            // open country: the bot's own side, nothing to keep in
                foreach (Entity e in near)
                {
                    if (!by.Contains(e) && InGround(g, e)) by.Add(e);
                }
            }
            return by;
        }

        /// <summary>For a failed walk: the pen gate the bot kept shut on the way (gates=false), if there was one just now.</summary>
        string PenNote()
        {
            if (lastPenGate == null || Seconds - lastPenGateAt > 30 || !PenGatesKeptShut()) return "";
            return "; I did not open " + lastPenGate + " (gates=false keeps pen gates shut)";
        }

        // ---- troughs ----

        class TroughPlan
        {
            public BlockPos Root, Other;
            public BlockTroughBase Block;
            public BlockEntityTrough Be;
            public List<Entity> Animals = new List<Entity>();
            public List<Ground> Pens = new List<Ground>();
            public ContentConfig Cfg;
            public ItemStack Food;
            public int Need, Give;
            public string Note;
            public List<Beast> Beasts = new List<Beast>();
            public int Want, Have;              // portions the animals want now, portions lying in the trough
            public int[] Left;                  // need=true: [0] portions the pen still wants (shared by its troughs), [1] lying in them
        }

        class FeedSpot
        {
            public BlockPos Cell;
            public Vec3d Feet, Aim;
            public double Score;
        }

        bool Eats(Entity animal, ItemStack food, BlockTroughBase trough)
        {
            CreatureDiet d = DietOf(animal);
            return d != null && food != null && d.Matches(food) && !trough.UnsuitableForEntity(animal.Code.Path);
        }

        /// <summary>The trough a block belongs to: its root (with the block entity) and the other half of a double trough.</summary>
        TroughPlan TroughAt(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var tb = ba.GetBlock(p) as BlockTroughBase;
            if (tb == null) return null;
            BlockPos root = p.AddCopy(tb.RootOffset.X, tb.RootOffset.Y, tb.RootOffset.Z);
            var be = ba.GetBlockEntity(root) as BlockEntityTrough;
            var rb = ba.GetBlock(root) as BlockTroughBase;
            if (be == null || rb == null || be.contentConfigs == null) return null;
            var dbl = rb as BlockTroughDoubleBlock;
            return new TroughPlan { Root = root, Other = dbl == null ? null : dbl.OtherPartPos(root), Block = rb, Be = be };
        }

        IEnumerable<BlockPos> PartsOf(TroughPlan t)
        {
            yield return t.Root;
            if (t.Other != null) yield return t.Other;
        }

        /// <summary>Whether the animals of the pen can get at the trough: they stand beside it or on it.</summary>
        bool Touches(Ground g, TroughPlan t)
        {
            foreach (BlockPos c in PartsOf(t))
            {
                if (g.Has(c.UpCopy())) return true;
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = c.AddCopy(f);
                    if (g.Has(n) || g.Has(n.UpCopy()) || g.Has(n.DownCopy())) return true;
                }
            }
            return false;
        }

        /// <summary>Points on the trough a player would aim at: over the rim, inside, middle.</summary>
        List<Vec3d> AimPoints(TroughPlan t)
        {
            var pts = new List<Vec3d>();
            IBlockAccessor ba = sapi.World.BlockAccessor;
            foreach (BlockPos c in PartsOf(t))
            {
                Cuboidf[] boxes = ba.GetBlock(c).GetSelectionBoxes(ba, c);
                if (boxes == null) continue;
                foreach (Cuboidf b in boxes)
                {
                    if (b == null) continue;
                    double y = c.Y + b.Y2 - 0.03;
                    double mx = c.X + (b.X1 + b.X2) / 2, mz = c.Z + (b.Z1 + b.Z2) / 2;
                    pts.Add(new Vec3d(mx, y, mz));
                    for (int i = -1; i <= 1; i += 2)
                    {
                        for (int j = -1; j <= 1; j += 2)
                        {
                            pts.Add(new Vec3d(mx + i * ((b.X2 - b.X1) / 2 - 0.12), y, mz + j * ((b.Z2 - b.Z1) / 2 - 0.12)));
                        }
                    }
                    pts.Add(new Vec3d(mx, c.Y + (b.Y1 + b.Y2) / 2, mz));
                }
            }
            return pts;
        }

        /// <summary>
        /// The point of the trough a player's eye at `eye` reaches: within reach, and the first thing the line hits
        /// (by the selection boxes the game aims with: carved blocks with holes, fences, the trough) is the trough.
        /// Plants and other things one walks through are looked past. Null: the trough cannot be reached from there.
        /// </summary>
        Vec3d SeenAim(Vec3d eye, List<Vec3d> aims, TroughPlan t)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockFilter solid = (pos, block) =>
            {
                if (block is BlockTroughBase) return true;
                Cuboidf[] boxes = block.GetCollisionBoxes(ba, pos);
                return boxes != null && boxes.Length > 0;
            };
            EntityFilter none = e => false;
            Vec3d best = null;
            double bestD = double.MaxValue;
            foreach (Vec3d a in aims)
            {
                double d = eye.DistanceTo(a);
                if (d > Reach - 0.3 || d >= bestD) continue;
                Vec3d dir = new Vec3d(a.X - eye.X, a.Y - eye.Y, a.Z - eye.Z);
                double len = dir.Length();
                if (len < 0.01) continue;
                Vec3d to = new Vec3d(a.X + dir.X / len * 0.2, a.Y + dir.Y / len * 0.2, a.Z + dir.Z / len * 0.2);
                BlockSelection bs = null;
                EntitySelection es = null;
                sapi.World.RayTraceForSelection(eye, to, ref bs, ref es, solid, none);
                if (bs == null) continue;
                bool hit = false;
                foreach (BlockPos c in PartsOf(t)) if (bs.Position.Equals(c)) hit = true;
                if (!hit) continue;
                best = a;
                bestD = d;
            }
            return best;
        }

        /// <summary>What blocks the eye's line to the trough's middle (for the report when no spot sees it).</summary>
        string FirstHit(Vec3d eye, TroughPlan t)
        {
            BlockSelection bs = null;
            EntitySelection es = null;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockFilter solid = (pos, block) => block is BlockTroughBase || (block.GetCollisionBoxes(ba, pos) ?? new Cuboidf[0]).Length > 0;
            EntityFilter none = e => false;
            sapi.World.RayTraceForSelection(eye, MidOf(t.Root), ref bs, ref es, solid, none);
            return bs == null ? "nothing" : ba.GetBlock(bs.Position).Code.ToShortString() + " at " + P(bs.Position);
        }

        /// <summary>
        /// Places outside every pen from which the bot reaches the trough, best first: level with it, close to it,
        /// close to the bot. A place is a cell one stands in; the eye is that of the bot standing in its middle.
        /// </summary>
        List<FeedSpot> FeedSpots(TroughPlan t, List<Ground> pens)
        {
            var spots = new List<FeedSpot>();
            IBlockAccessor ba = sapi.World.BlockAccessor;
            List<Vec3d> aims = AimPoints(t);
            int x1 = t.Root.X, x2 = t.Root.X, z1 = t.Root.Z, z2 = t.Root.Z;
            if (t.Other != null)
            {
                x1 = Math.Min(x1, t.Other.X); x2 = Math.Max(x2, t.Other.X);
                z1 = Math.Min(z1, t.Other.Z); z2 = Math.Max(z2, t.Other.Z);
            }
            Vec3d me = bot.ServerPos.XYZ;
            // A pit trap's trough (Livestock.cs) is fed from the pit's rim, never from down in the pit.
            int pitDepth = PitDepthAt(t.Root, out List<BlockPos> pitFloor);
            for (int x = x1 - 4; x <= x2 + 4; x++)
            {
                for (int z = z1 - 4; z <= z2 + 4; z++)
                {
                    for (int y = t.Root.Y - 2; y <= t.Root.Y + 2; y++)
                    {
                        var c = new BlockPos(x, y, z, 0);
                        double feet;
                        if (!StandIn(c, out feet) || !Free(c.UpCopy())) continue;
                        if (feet - t.Root.Y > 1.2 + pitDepth || t.Root.Y - feet > 1.2) continue;          // not up on a wall
                        if (pitFloor != null && InPit(c, pitFloor, pitDepth)) continue;
                        bool onIt = false;
                        foreach (BlockPos p in PartsOf(t)) if (p.X == x && p.Z == z) onIt = true;
                        if (onIt) continue;
                        if (ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0) continue;
                        bool inPen = false;
                        foreach (Ground g in pens) if (g.Cells.Count <= PenSmallCells && g.Has(c)) { inPen = true; break; }
                        if (inPen) continue;
                        var at = new Vec3d(x + 0.5, feet, z + 0.5);
                        Vec3d aim = SeenAim(EyeAt(at), aims, t);
                        if (aim == null) continue;
                        double near = double.MaxValue;
                        foreach (BlockPos p in PartsOf(t)) near = Math.Min(near, Math.Sqrt(Sq(p.X - x) + Sq(p.Z - z)));
                        // By a pit: the nearest place on its rim that reaches, not a walk round its edge (03.11 stand: the walk
                        // to the rim's far side slipped the bot into the pit).
                        spots.Add(new FeedSpot { Cell = c, Feet = at, Aim = aim, Score = Math.Abs(feet - t.Root.Y) * 2 + near
                            + me.DistanceTo(at) * (pitDepth > 0 ? 3 : 0.1) });
                    }
                }
            }
            spots.Sort((a, b) => a.Score.CompareTo(b.Score));
            return spots;
        }

        /// <summary>The first spots in order, those the bot walks to without a door first (a few of each are enough).</summary>
        List<FeedSpot> ByWay(List<FeedSpot> spots)
        {
            var direct = new List<FeedSpot>();
            var rest = new List<FeedSpot>();
            Vec3d me = bot.ServerPos.XYZ;
            for (int i = 0; i < spots.Count && i < 24 && direct.Count < 4; i++)
            {
                FeedSpot s = spots[i];
                if (me.DistanceTo(s.Feet) < 1.6 || PathExists(me, s.Feet, 0)) direct.Add(s);
                else rest.Add(s);
            }
            direct.AddRange(rest);
            return direct;
        }

        /// <summary>Tops up the right hand with the food from the bag; whether it holds at least `need` of it.</summary>
        bool FoodInHand(System.Func<ItemStack, bool> isFood, int need)
        {
            ItemSlot hand = bot.RightHandItemSlot;
            if (hand.Empty || !isFood(hand.Itemstack))
            {
                if (!Equip(isFood)) return false;
            }
            for (int i = 0; i < bag.Count && hand.StackSize < need; i++)
            {
                if (bag[i].Empty || !isFood(bag[i].Itemstack)) continue;
                // Deliberately combine a portion, just as a player drags one stack onto another.
                // The game's merge validates compatibility and preserves weighted freshness.
                var move = new ItemStackMoveOperation(sapi.World, EnumMouseButton.Left,
                    (EnumModifierKey)0, EnumMergePriority.DirectMerge, need - hand.StackSize);
                bag[i].TryPutInto(hand, ref move);
            }
            if (hand.StackSize < need)
            {
                // If stack attributes prevent merging, try an already complete portion instead.
                int best = -1;
                for (int i = 0; i < bag.Count; i++)
                {
                    if (!bag[i].Empty && isFood(bag[i].Itemstack) && bag[i].StackSize > (best < 0 ? hand.StackSize : bag[best].StackSize)) best = i;
                }
                if (best >= 0)
                {
                    ItemStack held = hand.Itemstack;
                    hand.Itemstack = bag[best].Itemstack;
                    bag[best].Itemstack = held;
                    bag[best].MarkDirty();
                }
            }
            SaveBag();
            hand.MarkDirty();
            SyncGear();
            return hand.StackSize >= need;
        }

        /// <summary>
        /// feed [what=] [x= z= | pos= | player=] [r=16] [n=portions] [need=true] [look=true]: fills the troughs of the
        /// animals around with food from the bag that they eat, from outside their pens. need=true gives only what they
        /// want now (females eating towards a litter, thin ones), not a full trough: males and the young eat whatever lies
        /// there. look=true only tells what it would do, and how the animals look. A trough pointed at (x,z or pos) is
        /// filled even with no animals at it.
        /// </summary>
        IEnumerable<object> FeedSkill(JObject o)
        {
            bool look = ((bool?)o["look"] ?? false) || ((bool?)o["check"] ?? false);
            bool need = (bool?)o["need"] ?? false;      // only what the animals want now (a litter, weight), not a full trough
            int r = Math.Min(32, (int?)o["r"] ?? 16);
            int most = (int?)o["n"] ?? 1000;
            string what = (string)o["what"] ?? (string)o["text"];
            if (what != null && (what.Trim().Length == 0 || what == "auto" || what == "all")) what = null;
            System.Func<ItemStack, bool> named = what == null ? null : Matcher(what.Trim());
            string forPlayer = ForPlayer(o);
            bool pointed = o["x"] != null || o["pos"] != null;
            Vec3d center = pointed || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            IBlockAccessor ba = sapi.World.BlockAccessor;

            // The troughs, nearest to the bot first (a pointed one: the trough there).
            var plans = new List<TroughPlan>();
            var seen = new HashSet<long>();
            foreach (BlockPos p in FindBlocks(center, pointed ? 2 : r, pointed ? 2 : 6, b => b is BlockTroughBase, 64))
            {
                TroughPlan t = TroughAt(p);
                if (t == null || !seen.Add(Key(t.Root))) continue;
                plans.Add(t);
                if (pointed) break;
            }
            if (plans.Count == 0) throw new TaskFail("no trough " + (pointed ? "at " + P(center) : "within " + r + " m"));
            Vec3d me = bot.ServerPos.XYZ;
            plans.Sort((a, b) => MidOf(a.Root).DistanceTo(me).CompareTo(MidOf(b.Root).DistanceTo(me)));

            var free = new List<Entity>();
            List<Ground> pens = PensAround(center, r + 8, free);
            yield return null;

            // Whose trough it is, and what of the bag goes into it.
            var carried = new Dictionary<string, int>();
            foreach (TroughPlan t in plans)
            {
                foreach (Ground g in pens)
                {
                    if (!Touches(g, t)) continue;
                    t.Pens.Add(g);
                    t.Animals.AddRange(g.Animals);
                }
                if (t.Pens.Count == 0)
                {
                    foreach (Entity e in free) if (e.ServerPos.DistanceTo(MidOf(t.Root)) < 6) t.Animals.Add(e);
                }
                if (t.Animals.Count == 0 && !pointed)
                {
                    t.Note = "no animals at it";
                    continue;
                }
                ItemSlot cur = t.Be.Inventory[0];
                foreach (Entity e in t.Animals) t.Beasts.Add(LookAt(e));
                foreach (Beast b in t.Beasts)
                {
                    if (b.Breeding) t.Want += b.PortionsWanted;
                    if (b.Thin) t.Want++;
                }
                ContentConfig held = cur.Empty ? null : ItemSlotTrough.getContentConfig(sapi.World, t.Be.contentConfigs, cur);
                t.Have = cur.Empty ? 0 : cur.StackSize / Math.Max(1, held == null ? 1 : held.QuantityPerFillLevel);
                int bestEaters = -1, bestCount = 0;
                var short_ = new List<string>();
                var refused = new List<string>();       // named but not a thing this trough takes at all (e500: hay-aged, the trough takes hay-normal-ud)
                var slots = new List<ItemSlot>();
                for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
                slots.Add(bot.RightHandItemSlot);
                slots.Add(bot.LeftHandItemSlot);
                foreach (ItemSlot s in slots)
                {
                    if (s == null || s.Empty || (named != null && !named(s.Itemstack))) continue;
                    ContentConfig cfg = ItemSlotTrough.getContentConfig(sapi.World, t.Be.contentConfigs, s);
                    if (cfg == null)
                    {
                        if (named != null && !refused.Contains(CodeOf(s.Itemstack))) refused.Add(CodeOf(s.Itemstack));
                        continue;
                    }
                    if (!cur.Empty && !s.Itemstack.Equals(sapi.World, cur.Itemstack, GlobalConstants.IgnoredStackAttributes)) continue;
                    int eaters = 0;
                    foreach (Entity e in t.Animals) if (Eats(e, s.Itemstack, t.Block)) eaters++;
                    if (t.Animals.Count > 0 && eaters == 0) continue;
                    ItemStack food = s.Itemstack;
                    int count = CountCarried(st => st != null && st.Equals(sapi.World, food, GlobalConstants.IgnoredStackAttributes));
                    int portions = count / Math.Max(1, cfg.QuantityPerFillLevel);
                    if (portions == 0)
                    {
                        string few = CodeOf(food) + " x" + count + " (a portion is " + cfg.QuantityPerFillLevel + ")";
                        if (!short_.Contains(few)) short_.Add(few);
                        continue;
                    }
                    if (eaters > bestEaters || (eaters == bestEaters && portions > bestCount))
                    {
                        bestEaters = eaters;
                        bestCount = portions;
                        t.Cfg = cfg;
                        t.Food = food.Clone();
                    }
                }
                if (t.Cfg == null)
                {
                    var takes = new List<string>();
                    foreach (ContentConfig cfg in t.Be.contentConfigs)
                    {
                        ItemStack st = cfg.Content == null ? null : cfg.Content.ResolvedItemstack;
                        if (st == null) continue;
                        foreach (Entity e in t.Animals)
                        {
                            if (Eats(e, st, t.Block)) { takes.Add(cfg.Code + " (" + CodeOf(st) + ")"); break; }
                        }
                    }
                    t.Note = (!cur.Empty ? "it holds " + CodeOf(cur) + " and I carry not a portion of it"
                        : "I carry nothing for it that they eat" + (what != null ? " (" + what + ")" : ""))
                        + (refused.Count > 0 ? "; this trough does not take " + string.Join(", ", refused.ToArray()) + " at all" : "")
                        + (short_.Count > 0 ? "; too little: " + string.Join(", ", short_.ToArray()) : "")
                        + (takes.Count > 0 ? "; for " + (t.Animals.Count > 0 ? "them" : "it") + " it takes: " + string.Join(", ", takes.ToArray()) : "");
                    continue;
                }
                int qpl = Math.Max(1, t.Cfg.QuantityPerFillLevel);
                t.Need = Math.Max(0, (t.Cfg.MaxFillLevels * qpl - (cur.Empty ? 0 : cur.StackSize)) / qpl);
                if (t.Need == 0) t.Note = "full";
                string key = t.Food.Collectible.Code.ToShortString();
                if (!carried.ContainsKey(key)) carried[key] = CountCarried(st => st != null && st.Equals(sapi.World, t.Food, GlobalConstants.IgnoredStackAttributes));
            }
            // need=true: the troughs of one pen share what its animals want, less what already lies in them.
            if (need)
            {
                var pools = new Dictionary<object, int[]>();
                foreach (TroughPlan t in plans)
                {
                    if (t.Cfg == null) continue;
                    object k = t.Pens.Count > 0 ? (object)t.Pens[0] : t;
                    int[] l;
                    if (!pools.TryGetValue(k, out l))
                    {
                        l = new int[2];
                        pools[k] = l;
                    }
                    l[0] = Math.Max(l[0], t.Want);
                    l[1] += t.Have;
                    t.Left = l;
                }
                foreach (int[] l in pools.Values) l[0] = Math.Max(0, l[0] - l[1]);
                foreach (TroughPlan t in plans)
                {
                    if (t.Left == null || t.Need == 0 || t.Left[0] > 0) continue;
                    t.Note = t.Want == 0 ? "they need no food now (no female eating towards a litter, nobody thin)"
                        : "the " + t.Left[1] + " portions in their troughs are enough for now (they want " + t.Want + ")";
                }
            }
            // Shares: a portion each in turn, so that one kind of food goes round the troughs that want it.
            bool more = true;
            while (more)
            {
                more = false;
                foreach (TroughPlan t in plans)
                {
                    if (t.Cfg == null || t.Give >= t.Need || t.Give >= most || (t.Left != null && t.Left[0] <= 0)) continue;
                    string key = t.Food.Collectible.Code.ToShortString();
                    int qpl = Math.Max(1, t.Cfg.QuantityPerFillLevel);
                    if (carried[key] < qpl) continue;
                    carried[key] -= qpl;
                    t.Give++;
                    if (t.Left != null) t.Left[0]--;
                    more = true;
                }
            }

            if (look)
            {
                var sb = new StringBuilder();
                foreach (TroughPlan t in plans)
                {
                    ItemSlot cur = t.Be.Inventory[0];
                    sb.Append(sb.Length > 0 ? "\n" : "").Append("trough ").Append(P(t.Root)).Append(t.Other != null ? " + " + P(t.Other) : "")
                      .Append(' ').Append(t.Block.Code.ToShortString()).Append(": ");
                    if (cur.Empty) sb.Append("empty");
                    else
                    {
                        ContentConfig c0 = ItemSlotTrough.getContentConfig(sapi.World, t.Be.contentConfigs, cur);
                        int q0 = c0 == null ? 1 : Math.Max(1, c0.QuantityPerFillLevel);
                        sb.Append(CodeOf(cur)).Append(" x").Append(cur.StackSize).Append(" = ").Append(cur.StackSize / q0)
                          .Append('/').Append(c0 == null ? 0 : c0.MaxFillLevels).Append(" portions");
                    }
                    if (t.Animals.Count > 0) sb.Append("; animals: ").Append(AnimalsText(t.Animals));
                    if (t.Beasts.Count > 0)
                    {
                        sb.Append("; as I see them: ");
                        for (int i = 0; i < t.Beasts.Count; i++) sb.Append(i > 0 ? "; " : "").Append(t.Beasts[i].Text);
                        sb.Append("; they want ").Append(t.Want).Append(" portions now, ").Append(t.Have).Append(" lie in the trough");
                    }
                    foreach (Ground g in t.Pens)
                    {
                        sb.Append("; pen ").Append(g.Box);
                        var shut = new List<string>();
                        foreach (BlockPos gate in GatesOf(g))
                        {
                            bool opened;
                            IsDoor(gate, out opened);
                            shut.Add(P(gate) + (opened ? " OPEN!" : " shut"));
                        }
                        if (shut.Count > 0) sb.Append(", gates ").Append(string.Join(", ", shut.ToArray()));
                    }
                    if (t.Cfg != null)
                    {
                        sb.Append("; from my bag: ").Append(t.Food.Collectible.Code.ToShortString()).Append(" for ").Append(t.Give).Append(" of ")
                          .Append(t.Need).Append(" missing portions (").Append(t.Cfg.QuantityPerFillLevel).Append(" a portion)");
                    }
                    if (t.Note != null) sb.Append("; ").Append(t.Note);
                    // Machine-readable diet choices for the shared farm scheduler.
                    // Actual trough configs and nearby animals decide compatibility.
                    var compatible = new List<string>();
                    foreach (ContentConfig cfg in t.Be.contentConfigs)
                    {
                        ItemStack st = cfg.Content?.ResolvedItemstack;
                        if (st == null || (!cur.Empty && st.Collectible != cur.Itemstack.Collectible)) continue;
                        foreach (Entity e in t.Animals) if (Eats(e, st, t.Block))
                        {
                            compatible.Add(st.Collectible.Code.ToShortString() + "@" + Math.Max(1, cfg.QuantityPerFillLevel));
                            break;
                        }
                    }
                    if (compatible.Count > 0) sb.Append("; compatible feed: ").Append(string.Join("|", compatible));
                    if (t.Animals.Count == 0 && t.Note == "no animals at it") continue;
                    List<FeedSpot> spots = FeedSpots(t, pens);
                    if (spots.Count == 0)
                    {
                        sb.Append("; no place outside the pens to reach it from (from ").Append(P(me)).Append(" my eye's line hits ")
                          .Append(FirstHit(EyeAt(me), t)).Append(")");
                        continue;
                    }
                    List<FeedSpot> ordered = ByWay(spots);
                    FeedSpot s0 = ordered[0];
                    bool direct = me.DistanceTo(s0.Feet) < 1.6 || PathExists(me, s0.Feet, 0);
                    sb.Append("; I would stand at ").Append(P(s0.Cell)).Append(" (").Append(spots.Count).Append(" places reach it, eye ")
                      .Append(N(EyeAt(s0.Feet).DistanceTo(s0.Aim))).Append(" m from it), way there: ");
                    if (direct) sb.Append("yes");
                    else
                    {
                        BlockPos door, from, to;
                        if (FindDoorWay(me, s0.Feet, 0, out door, out from, out to)) sb.Append("through the door at ").Append(P(door));
                        else sb.Append("none").Append(PenNote());
                    }
                    yield return null;
                }
                job.Status = sb.ToString();
                yield break;
            }

            // Feeding: to a place outside the pen, the food in hand, a click per portion as a player fills a trough.
            string before = bot.RightHandItemSlot.Empty ? null : CodeOf(bot.RightHandItemSlot);
            var done = new List<string>();
            var skipped = new List<string>();
            foreach (TroughPlan t in plans)
            {
                if (t.Cfg == null || t.Give == 0)
                {
                    if (t.Note != null && t.Note != "no animals at it") skipped.Add(P(t.Root) + ": " + t.Note);
                    continue;
                }
                string blocked = UseBlocked(t.Root, forPlayer);
                if (blocked != null) { skipped.Add(P(t.Root) + ": " + blocked); continue; }
                Progress("going to the trough at " + P(t.Root) + " with " + t.Food.Collectible.Code.ToShortString());
                List<FeedSpot> spots = FeedSpots(t, pens);
                if (spots.Count == 0)
                {
                    skipped.Add(P(t.Root) + ": no place outside the pens to reach it from");
                    continue;
                }
                FeedSpot at = null;
                string why = null;
                int tries = 0;
                foreach (FeedSpot s in ByWay(spots))
                {
                    if (++tries > 4) break;
                    IEnumerator<object> walk = WalkTo(s.Feet, 0.45).GetEnumerator();
                    bool walked = true;
                    while (true)
                    {
                        try
                        {
                            if (!walk.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            why = f.Message;
                            walked = false;
                            break;
                        }
                        yield return walk.Current;
                    }
                    if (!walked) continue;
                    var ok = new bool[1];
                    foreach (object st in StepTo(s.Feet, 0.12, 3, ok)) yield return st;
                    Vec3d aim = SeenAim(EyeAt(bot.ServerPos.XYZ), AimPoints(t), t);
                    if (aim == null)
                    {
                        why = "from " + P(bot.ServerPos.XYZ) + " the trough is out of reach or hidden (" + FirstHit(EyeAt(bot.ServerPos.XYZ), t) + ")";
                        continue;
                    }
                    s.Aim = aim;
                    at = s;
                    break;
                }
                if (at == null)
                {
                    skipped.Add(P(t.Root) + ": could not get to a place to feed from" + (why != null ? " (" + why + ")" : ""));
                    continue;
                }
                ItemStack food = t.Food;
                // The same food however fresh: onions of two pickings lie in two stacks that do not merge (Аве, 10.10: «no more onion» with 49 in the bag).
                System.Func<ItemStack, bool> isFood = st => st != null && st.Collectible == food.Collectible;
                int qpl = Math.Max(1, t.Cfg.QuantityPerFillLevel);
                int cap = qpl * t.Cfg.MaxFillLevels;
                FaceTowards(at.Aim);
                yield return 0.3;
                int given = 0;
                string stop = null;
                while (given < t.Give)
                {
                    if (!FoodInHand(isFood, qpl)) { stop = "no more " + food.Collectible.Code.ToShortString(); break; }
                    var be = ba.GetBlockEntity(t.Root) as BlockEntityTrough;
                    if (be == null) { stop = "the trough is gone"; break; }
                    FaceTowards(at.Aim);
                    PlayAnim("interactstatic");
                    yield return 0.3;
                    StopAnim("interactstatic");
                    ItemSlot hand = bot.RightHandItemSlot;
                    ItemSlot into = be.Inventory[0];
                    if (!into.Empty && (!hand.Itemstack.Equals(sapi.World, into.Itemstack, GlobalConstants.IgnoredStackAttributes) || into.StackSize + qpl > cap))
                    {
                        stop = into.StackSize + qpl > cap ? "full" : "it holds " + CodeOf(into) + " now";
                        break;
                    }
                    if (into.Empty) into.Itemstack = hand.TakeOut(qpl);
                    else
                    {
                        hand.TakeOut(qpl);
                        into.Itemstack.StackSize += qpl;
                    }
                    into.MarkDirty();
                    hand.MarkDirty();
                    be.MarkDirty(true);
                    given++;
                    yield return 0.2;
                }
                SyncGear();
                var after = ba.GetBlockEntity(t.Root) as BlockEntityTrough;
                int now = after == null || after.Inventory[0].Empty ? 0 : after.Inventory[0].StackSize / qpl;
                if (given > 0)
                {
                    done.Add(P(t.Root) + ": +" + given + " portions of " + food.Collectible.Code.ToShortString() + " (" + given * qpl + "), now "
                        + now + "/" + t.Cfg.MaxFillLevels + (t.Animals.Count > 0 ? ", for " + AnimalsText(t.Animals) : "")
                        + (need ? " (they wanted " + t.Want + ")" : "") + "; I stood at " + P(at.Cell)
                        + (stop != null && stop != "full" ? "; stopped: " + stop : ""));
                }
                else skipped.Add(P(t.Root) + ": " + (stop ?? "nothing given"));
                foreach (Ground g in t.Pens)
                {
                    foreach (BlockPos gate in GatesOf(g))
                    {
                        bool opened;
                        if (IsDoor(gate, out opened) && opened) done.Add("the gate at " + P(gate) + " of that pen is OPEN");
                    }
                }
            }
            // What is left of the food back into the bag, and the hand as it was.
            if (!bot.RightHandItemSlot.Empty && CodeOf(bot.RightHandItemSlot) != before) Unequip();
            if (before != null && (bot.RightHandItemSlot.Empty || CodeOf(bot.RightHandItemSlot) != before)) Equip(st => CodeOf(st) == before);
            if (done.Count == 0) throw new TaskFail("fed nothing: " + (skipped.Count > 0 ? string.Join("; ", skipped.ToArray()) : "no trough with animals at it within " + r + " m"));
            job.Status = "fed: " + string.Join("; ", done.ToArray()) + (skipped.Count > 0 ? ". Not fed: " + string.Join("; ", skipped.ToArray()) : "")
                + ". " + CarriedText();
        }
    }
}
