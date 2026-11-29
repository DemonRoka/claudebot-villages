using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// A door into a doorway and a bed into a room, as a player puts them from the bag (20.11 «Проба» e223, e218: a
    /// resident with a door-solid-oak in the bag stood before an open cellar doorway, one with a hay bed in a finished
    /// house, and `build` said «takes more than one cell: that one goes up by hand» — they asked the players for cells).
    /// The bot finds the place itself, as a player looks round: a doorway — the door's height clear between two jambs,
    /// a floor under it, a way through it both sides, a lintel over it; a bed — two cells of the room's floor side by
    /// side, the head against a wall, away from the door, the rest of the floor still one walk. Then it sets them the
    /// way a plan's door and bed go up (Housing.cs PutDoor, PutBed: the leaf turned to the one who sets it from outside,
    /// as BEBehaviorDoor.getRotateYRad turns it to a player; the bed's head one step on, named for the way it faces,
    /// as BlockBed.TryPlaceBlock names it).
    ///   doorspot / bedspot — where it would go (at once, nothing moves); putdoor / putbed — go and set it.
    ///   putdoor [pos=x,y,z | near=x,y,z r=6] [box=x1,y1,z1,x2,y2,z2] [out=x,z] [what=door-code] [for=]
    ///   putbed  [feet=x,y,z [head=x,y,z] | near=x,y,z r=6] [box=…] [what=bed-code] [another=true] [for=]
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int SpotReach = 6;

        static BlockPos CellArg(JToken t)
        {
            if (!(t is JArray a) || a.Count < 3) return null;
            return new BlockPos((int)Math.Floor((double)a[0]), (int)Math.Floor((double)a[1]), (int)Math.Floor((double)a[2]), 0);
        }

        /// <summary>box=[x1,y1,z1,x2,y2,z2] (inclusive) as min/max corners, or null.</summary>
        static int[] BoxArg(JToken t)
        {
            if (!(t is JArray a) || a.Count < 6) return null;
            int[] v = new int[6];
            for (int i = 0; i < 6; i++) v[i] = (int)Math.Floor((double)a[i]);
            return new[] { Math.Min(v[0], v[3]), Math.Min(v[1], v[4]), Math.Min(v[2], v[5]), Math.Max(v[0], v[3]), Math.Max(v[1], v[4]), Math.Max(v[2], v[5]) };
        }

        static bool InBox(int[] box, BlockPos p, int grow)
        {
            return box == null || (p.X >= box[0] - grow && p.X <= box[3] + grow && p.Y >= box[1] - grow && p.Y <= box[4] + grow
                && p.Z >= box[2] - grow && p.Z <= box[5] + grow);
        }

        /// <summary>Where to look round: near=, pos=, the box's middle, else the bot's feet.</summary>
        BlockPos SpotCentre(JObject o, int[] box)
        {
            BlockPos c = CellArg(o["near"]) ?? CellArg(o["pos"]);
            if (c != null) return c;
            if (box != null) return new BlockPos((box[0] + box[3]) / 2, box[1] + 1, (box[2] + box[5]) / 2, 0);
            NeedBot();
            return FeetCell(bot.ServerPos.XYZ);
        }

        /// <summary>A wall's block: something the body bumps into, not a door, not a door's upper part.</summary>
        bool Jamb(BlockPos p)
        {
            if (Free(p)) return false;
            Block b = sapi.World.BlockAccessor.GetBlock(p);
            if (b is BlockMultiblock) return false;
            bool opened;
            return !IsDoor(p, out opened);
        }

        /// <summary>One can go on from this cell beside a doorway: level, a step up or a step down.</summary>
        bool WayOn(BlockPos e)
        {
            return (Free(e) && Free(e.UpCopy())) || (Free(e.UpCopy()) && Free(e.UpCopy(2))) || (Free(e.DownCopy()) && Free(e));
        }

        static bool ClearFor(Block b, Block what) => b.Id == 0 || b.IsReplacableBy(what);

        /// <summary>
        /// Whether a door of that height goes into the cell at (its lower cell): clear up to its height, a floor under it,
        /// jambs both sides, a way on both ways through. pass: the way through (toward one side); why: what is not right.
        /// </summary>
        bool Doorway(BlockPos at, Block door, int height, out BlockFacing pass, out bool lintel, out string why)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            pass = null;
            lintel = false;
            why = null;
            for (int i = 0; i < height; i++)
            {
                Block b = ba.GetBlock(at.UpCopy(i));
                if (!ClearFor(b, door)) { why = P(at.UpCopy(i)) + " is not clear (" + b.Code.ToShortString() + ")"; return false; }
            }
            if (Free(at.DownCopy())) { why = "nothing under " + P(at) + " for the door to stand on"; return false; }
            foreach (BlockFacing jamb in new[] { BlockFacing.EAST, BlockFacing.NORTH })
            {
                bool walls = true;
                for (int i = 0; i < height && walls; i++)
                {
                    walls = Jamb(at.UpCopy(i).AddCopy(jamb)) && Jamb(at.UpCopy(i).AddCopy(jamb.Opposite));
                }
                if (!walls) continue;
                BlockFacing through = jamb.GetCW();
                if (!WayOn(at.AddCopy(through)) || !WayOn(at.AddCopy(through.Opposite))) continue;
                pass = through;
                lintel = Jamb(at.UpCopy(height));
                return true;
            }
            why = "no doorway at " + P(at) + ": a door wants a wall on both sides of it " + height + " high and a way through";
            return false;
        }

        /// <summary>Which side of the doorway is outside: toward out=, then the open sky, then away from the box's middle,
        /// then the bot's side.</summary>
        BlockFacing OutSide(BlockPos at, BlockFacing pass, int height, JObject o, int[] box)
        {
            BlockPos a = at.AddCopy(pass), b = at.AddCopy(pass.Opposite);
            if (o["out"] is JArray op && op.Count >= 2)
            {
                double ox = (double)op[0], oz = (double)op[op.Count - 1];
                double da = Math.Pow(a.X + 0.5 - ox, 2) + Math.Pow(a.Z + 0.5 - oz, 2), db = Math.Pow(b.X + 0.5 - ox, 2) + Math.Pow(b.Z + 0.5 - oz, 2);
                if (Math.Abs(da - db) > 0.01) return da < db ? pass : pass.Opposite;
            }
            IBlockAccessor ba = sapi.World.BlockAccessor;
            bool skyA = ba.GetRainMapHeightAt(a.X, a.Z) < at.Y + height, skyB = ba.GetRainMapHeightAt(b.X, b.Z) < at.Y + height;
            if (skyA != skyB) return skyA ? pass : pass.Opposite;
            if (box != null)
            {
                double cx = (box[0] + box[3] + 1) / 2.0, cz = (box[2] + box[5] + 1) / 2.0;
                double da = Math.Pow(a.X + 0.5 - cx, 2) + Math.Pow(a.Z + 0.5 - cz, 2), db = Math.Pow(b.X + 0.5 - cx, 2) + Math.Pow(b.Z + 0.5 - cz, 2);
                if (Math.Abs(da - db) > 0.01) return da > db ? pass : pass.Opposite;
            }
            if (bot != null)
            {
                double dot = (bot.ServerPos.X - at.X - 0.5) * pass.Normali.X + (bot.ServerPos.Z - at.Z - 0.5) * pass.Normali.Z;
                if (dot < 0) return pass.Opposite;
            }
            return pass;
        }

        /// <summary>The door to set: what= (a door's code), else the first door carried; null with none.</summary>
        Block DoorToSet(string what)
        {
            if (!string.IsNullOrEmpty(what))
            {
                Block w = sapi.World.GetBlock(new AssetLocation(what.Contains(":") ? what : "game:" + what));
                return w != null && w.GetBehavior<BlockBehaviorDoor>() != null ? w : null;
            }
            foreach (ItemSlot s in CarriedSlots())
            {
                if (s.Empty) continue;
                Block b = s.Itemstack.Block;
                if (b != null && b.GetBehavior<BlockBehaviorDoor>() != null) return b;
            }
            return null;
        }

        /// <summary>
        /// The doorway for a door: pos= exactly, else the nearest within r of near= (inside the box, a cell round it, when
        /// one is given) that has a lintel. at, outside: the cell and the way out of it; why: none found.
        /// </summary>
        bool FindDoorway(JObject o, Block door, out BlockPos at, out BlockFacing outside, out bool lintel, out string why)
        {
            BehaviorDoorHeight(door, out int height);
            int[] box = BoxArg(o["box"]);
            at = null;
            outside = null;
            lintel = false;
            BlockFacing pass;
            BlockPos exact = CellArg(o["pos"]);
            if (exact != null)
            {
                if (!Doorway(exact, door, height, out pass, out lintel, out why)) return false;
                at = exact;
                outside = OutSide(at, pass, height, o, box);
                return true;
            }
            BlockPos c = SpotCentre(o, box);
            int r = Math.Max(1, Math.Min(12, (int?)o["r"] ?? SpotReach));
            // Without a building's box only a point named closely (a cell by the doorway, r up to 2): the nearest roofed
            // gap within 6 could be an alley under an overhang or another resident's doorway (review 20.11).
            if (box == null && (o["near"] == null || r > 2))
            {
                why = "which doorway? name the building (box= of it) or the doorway (pos=x,y,z, or near=x,y,z r=2); the skill: "
                    + "поставить дверь у дома N / в проём x,y,z";
                return false;
            }
            double best = double.MaxValue;
            string lastWhy = null;
            for (int dx = -r; dx <= r; dx++)
            {
                for (int dz = -r; dz <= r; dz++)
                {
                    for (int dy = -3; dy <= 3; dy++)
                    {
                        var p = new BlockPos(c.X + dx, c.Y + dy, c.Z + dz, 0);
                        if (!InBox(box, p, 1)) continue;
                        bool lin;
                        string w;
                        if (!Doorway(p, door, height, out pass, out lin, out w)) continue;
                        if (!lin) { lastWhy = "an opening at " + P(p) + " has nothing over it: no doorway (a lintel)"; continue; }
                        double d = dx * dx + dz * dz + dy * dy * 2;
                        if (d < best)
                        {
                            best = d;
                            at = p;
                            lintel = true;
                            outside = OutSide(p, pass, height, o, box);
                        }
                    }
                }
            }
            if (at != null) { why = null; return true; }
            why = "no free doorway " + height + " high within " + r + " of " + P(c) + (box != null ? " in that building" : "")
                + (lastWhy != null ? " (" + lastWhy + ")" : "") + " — a doorway is a gap in a wall " + height
                + " high, one wide, with a wall over it; a door that is in already is not a free one";
            return false;
        }

        static void BehaviorDoorHeight(Block door, out int height)
        {
            BlockBehaviorDoor bh = door == null ? null : door.GetBehavior<BlockBehaviorDoor>();
            height = bh == null ? 2 : Math.Max(1, bh.height);
        }

        /// <summary>Where one stands outside to set the door: a spot in the way out, one or two cells off, else that line.</summary>
        Vec3d DoorStand(BlockPos at, BlockFacing outside)
        {
            for (int k = 1; k <= 2; k++)
            {
                BlockPos col = at.AddCopy(outside.Normali.X * k, 0, outside.Normali.Z * k);
                for (int dy = 0; dy >= -2; dy--)
                {
                    BlockPos f = col.UpCopy(dy);
                    if (Standable(f)) return new Vec3d(f.X + 0.5, f.Y, f.Z + 0.5);
                }
                if (Standable(col.UpCopy())) return new Vec3d(col.X + 0.5, col.Y + 1, col.Z + 0.5);
            }
            BlockPos far = at.AddCopy(outside.Normali.X * 2, 0, outside.Normali.Z * 2);
            return new Vec3d(far.X + 0.5, far.Y, far.Z + 0.5);
        }

        /// <summary>doorspot: where the door would go, at once.</summary>
        string DoorSpotOrder(JObject o)
        {
            Block door = DoorToSet((string)o["what"]) ?? sapi.World.GetBlock(new AssetLocation("game:door-solid-oak"));
            BlockPos at;
            BlockFacing outside;
            bool lintel;
            string why;
            if (!FindDoorway(o, door, out at, out outside, out lintel, out why)) throw new TaskFail(why);
            BlockPos s = at.AddCopy(outside);
            return "a doorway at " + P(at) + ", outside to the " + outside.Code + " (" + s.X + " " + s.Z + ")"
                + (DoorToSet((string)o["what"]) == null ? "; no door in my bag" : "; my door: " + door.Code.ToShortString());
        }

        /// <summary>putdoor: a door from the bag into the doorway found, set from outside.</summary>
        IEnumerable<object> PutDoorSkill(JObject o)
        {
            NeedBot();
            Block door = DoorToSet((string)o["what"]);
            if (door == null)
            {
                throw new TaskFail(o["what"] != null ? "no such door: " + o["what"] : "no door in my bag or hands (" + CarriedText() + ")");
            }
            BlockPos at;
            BlockFacing outside;
            bool lintel;
            string why;
            if (!FindDoorway(o, door, out at, out outside, out lintel, out why)) throw new TaskFail(why);
            var outcome = new string[3];
            foreach (object s in PutDoor(at, door.Code.ToShortString(), DoorStand(at, outside), ForPlayer(o), outcome)) yield return s;
            if (outcome[2] == null) throw new TaskFail("door: " + (outcome[0] ?? "not set"));
            bool opened;
            if (outcome[2].StartsWith("placed") && !IsDoor(at, out opened)) throw new TaskFail("door: set, but no door stands at " + P(at));
            job.Status = "door: " + outcome[2] + ", outside to the " + outside.Code + " (" + door.Code.ToShortString() + ")";
        }

        // ---- the bed ----

        /// <summary>A cell of a room's floor: free for the body two high, a floor under it, a roof over it.</summary>
        bool RoomFloor(BlockPos p)
        {
            if (!Free(p) || !Free(p.UpCopy()) || Free(p.DownCopy())) return false;
            Block b = sapi.World.BlockAccessor.GetBlock(p);
            if (b.Id != 0 && !b.IsReplacableBy(sapi.World.GetBlock(new AssetLocation("game:bed-hay-head-north")) ?? b)) return false;
            return sapi.World.BlockAccessor.GetRainMapHeightAt(p.X, p.Z) > p.Y + 1;
        }

        static long FloorKey(BlockPos p) => ((long)(p.X & 0xFFFFF) << 40) | ((long)(p.Y & 0xFFFFF) << 20) | (long)(p.Z & 0xFFFFF);

        /// <summary>The floor cells joined to start (four ways, one level), within the box or r of it, up to 600.</summary>
        List<BlockPos> FloorFrom(BlockPos start, int[] box, int r, HashSet<long> seen)
        {
            var cells = new List<BlockPos>();
            var todo = new Queue<BlockPos>();
            todo.Enqueue(start);
            seen.Add(FloorKey(start));
            while (todo.Count > 0 && cells.Count < 600)
            {
                BlockPos p = todo.Dequeue();
                cells.Add(p);
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = p.AddCopy(f);
                    if (seen.Contains(FloorKey(n))) continue;
                    if (box != null ? !InBox(box, n, 0) : Math.Abs(n.X - start.X) > r || Math.Abs(n.Z - start.Z) > r) continue;
                    if (!RoomFloor(n)) continue;
                    seen.Add(FloorKey(n));
                    todo.Enqueue(n);
                }
            }
            return cells;
        }

        /// <summary>Whether the floor, the two cells taken out, is still one walk (every cell reaches every other).</summary>
        static bool StillOneWalk(List<BlockPos> floor, HashSet<long> inFloor, BlockPos a, BlockPos b)
        {
            long ka = FloorKey(a), kb = FloorKey(b);
            BlockPos first = null;
            foreach (BlockPos p in floor)
            {
                long k = FloorKey(p);
                if (k != ka && k != kb) { first = p; break; }
            }
            if (first == null) return false;
            var seen = new HashSet<long> { ka, kb, FloorKey(first) };
            var todo = new Queue<BlockPos>();
            todo.Enqueue(first);
            int n = 1;
            while (todo.Count > 0)
            {
                BlockPos p = todo.Dequeue();
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos q = p.AddCopy(f);
                    long k = FloorKey(q);
                    if (!inFloor.Contains(k) || seen.Contains(k)) continue;
                    seen.Add(k);
                    n++;
                    todo.Enqueue(q);
                }
            }
            return n == floor.Count - 2;
        }

        /// <summary>What a bed is made of from a carried one (bed-hay-head-north → bed-hay), what= first; null with none.</summary>
        string BedToSet(string what)
        {
            if (!string.IsNullOrEmpty(what))
            {
                string w = what.Contains(":") ? what.Substring(what.IndexOf(':') + 1) : what;
                return BedMaterial(w) ?? w;
            }
            foreach (ItemSlot s in CarriedSlots())
            {
                if (!s.Empty && s.Itemstack.Collectible is BlockBed) return BedMaterial(s.Itemstack.Collectible.Code.Path);
            }
            return null;
        }

        static string BedMaterial(string path)
        {
            if (path == null) return null;
            foreach (string part in new[] { "-head-", "-feet-" })
            {
                int i = path.IndexOf(part, StringComparison.Ordinal);
                if (i > 0) return path.Substring(0, i);
            }
            return null;
        }

        /// <summary>
        /// The bed's place: feet= (head= or the way that puts the head to a wall), else the best two cells of the room's
        /// floor round near= (the box: the building's): head against a wall, neither cell by a door or the way out, the
        /// rest of the floor one walk, along a side wall if it can be; nearest the middle of the floor at a tie.
        /// </summary>
        bool FindBedSpot(JObject o, out BlockPos feet, out BlockPos head, out string why)
        {
            int[] box = BoxArg(o["box"]);
            feet = CellArg(o["feet"]);
            head = CellArg(o["head"]);
            why = null;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // A bed goes into a house named by its box (the resident's own or the one it was asked for): never onto any
            // roofed floor round a point (review 20.11: someone else's house, a lean-to over the street).
            if (box == null) { why = "which house? box= of the house the bed goes into (the skill: поставить кровать [в доме N])"; return false; }
            foreach (BlockPos q in new[] { feet, head })
            {
                if (q != null && !InBox(box, q, 0)) { why = P(q) + " is not inside that house (" + box[0] + " " + box[1] + " " + box[2] + " … " + box[3] + " " + box[4] + " " + box[5] + ")"; return false; }
            }
            if (feet != null && head != null)
            {
                if (Math.Abs(feet.X - head.X) + Math.Abs(feet.Z - head.Z) != 1 || feet.Y != head.Y) { why = "the head goes one cell beside the feet, on one level"; return false; }
                if (!RoomFloor(feet) || !RoomFloor(head)) { why = "no room on the floor there for the bed (free two high, a floor under it, a roof over it)"; return false; }
                return true;
            }
            BlockPos c = feet ?? SpotCentre(o, box);
            int r = Math.Max(1, Math.Min(12, (int?)o["r"] ?? SpotReach));
            // the floor: the cells joined to the one nearest the centre (a box: its largest floor)
            var seen = new HashSet<long>();
            List<BlockPos> floor = null;
            if (feet != null)
            {
                if (!RoomFloor(feet)) { why = "no room on the floor at " + P(feet) + " (free two high, a floor under it, a roof over it)"; return false; }
                floor = FloorFrom(feet, box, r, seen);
            }
            else
            {
                var starts = new List<BlockPos>();
                int ylo = box != null ? box[1] : c.Y - 3, yhi = box != null ? box[4] : c.Y + 3;
                int x0 = box != null ? box[0] : c.X - r, x1 = box != null ? box[3] : c.X + r;
                int z0 = box != null ? box[2] : c.Z - r, z1 = box != null ? box[5] : c.Z + r;
                for (int x = x0; x <= x1; x++)
                    for (int z = z0; z <= z1; z++)
                        for (int y = ylo; y <= yhi; y++)
                        {
                            var p = new BlockPos(x, y, z, 0);
                            if (RoomFloor(p)) starts.Add(p);
                        }
                starts.Sort((a, b) => (Math.Abs(a.X - c.X) + Math.Abs(a.Z - c.Z) + 2 * Math.Abs(a.Y - c.Y)).CompareTo(Math.Abs(b.X - c.X) + Math.Abs(b.Z - c.Z) + 2 * Math.Abs(b.Y - c.Y)));
                foreach (BlockPos s in starts)
                {
                    if (seen.Contains(FloorKey(s))) continue;
                    List<BlockPos> part = FloorFrom(s, box, r, seen);
                    if (floor == null || (box != null && part.Count > floor.Count)) floor = part;
                    if (box == null) break;
                }
            }
            if (floor == null || floor.Count < 3)
            {
                why = "no room for a bed " + (box != null ? "in that building" : "within " + r + " of " + P(c)) + ": a bed wants two cells of floor under a roof and one more to stand by it"
                    + (floor != null ? " (floor found: " + floor.Count + " cells)" : " (no floor under a roof there)");
                return false;
            }
            var inFloor = new HashSet<long>();
            foreach (BlockPos p in floor) inFloor.Add(FloorKey(p));
            // doors and ways out: a door at the floor's edge, or a free cell beside the floor that is no floor (a doorway out)
            var exits = new List<BlockPos>();
            double mx = 0, mz = 0;
            foreach (BlockPos p in floor)
            {
                mx += p.X;
                mz += p.Z;
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = p.AddCopy(f);
                    if (inFloor.Contains(FloorKey(n))) continue;
                    bool opened;
                    if (IsDoor(n, out opened) || IsDoor(n.DownCopy(), out opened) || (Free(n) && Free(n.UpCopy()))) exits.Add(n);
                }
            }
            mx /= floor.Count;
            mz /= floor.Count;
            if (!((bool?)o["another"] ?? false))
            {
                foreach (BlockPos p in floor)
                {
                    foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                    {
                        if (ba.GetBlock(p.AddCopy(f)) is BlockBed) { why = "a bed stands here already at " + P(p.AddCopy(f)) + " (another=true for one more)"; return false; }
                    }
                }
            }
            double best = double.MinValue;
            BlockPos bf = null, bh = null;
            foreach (BlockPos f0 in (feet != null ? new List<BlockPos> { feet } : floor))
            {
                foreach (BlockFacing d in BlockFacing.HORIZONTALS)
                {
                    BlockPos h0 = f0.AddCopy(d);
                    if (!inFloor.Contains(FloorKey(h0))) continue;
                    if (!Jamb(h0.AddCopy(d))) continue;                 // the head to a wall
                    double near = double.MaxValue;
                    foreach (BlockPos e in exits)
                    {
                        near = Math.Min(near, Math.Min(Math.Abs(e.X - f0.X) + Math.Abs(e.Z - f0.Z), Math.Abs(e.X - h0.X) + Math.Abs(e.Z - h0.Z)));
                    }
                    if (near <= 1) continue;                            // not in the door's way
                    if (!StillOneWalk(floor, inFloor, f0, h0)) continue;
                    double score = Math.Min(near, 6);
                    BlockFacing side = d.GetCW();
                    if (Jamb(f0.AddCopy(side)) && Jamb(h0.AddCopy(side))) score += 3;
                    if (Jamb(f0.AddCopy(side.Opposite)) && Jamb(h0.AddCopy(side.Opposite))) score += 3;
                    score -= 0.05 * (Math.Abs(f0.X + 0.5 - mx) + Math.Abs(f0.Z + 0.5 - mz));
                    if (score > best)
                    {
                        best = score;
                        bf = f0;
                        bh = h0;
                    }
                }
            }
            if (bf == null)
            {
                why = (feet != null ? "the bed does not go at " + P(feet) : "no place for a bed on the floor of " + floor.Count + " cells")
                    + ": its head wants a wall, it must not stand by the door nor cut the floor in two (ways out: " + ExitsText(exits) + ")";
                return false;
            }
            feet = bf;
            head = bh;
            return true;
        }

        static string ExitsText(List<BlockPos> exits)
        {
            var seen = new HashSet<long>();
            var parts = new List<string>();
            foreach (BlockPos e in exits)
            {
                if (!seen.Add(FloorKey(e))) continue;
                if (parts.Count < 6) parts.Add(P(e));
            }
            return parts.Count == 0 ? "none" : string.Join("; ", parts) + (seen.Count > parts.Count ? "…" : "");
        }

        /// <summary>The side a bed is named for: the opposite of the way from its feet to its head (BlockBed.TryPlaceBlock).</summary>
        static string BedSide(BlockPos feet, BlockPos head)
        {
            BlockFacing d = BlockFacing.FromNormal(new Vec3i(head.X - feet.X, 0, head.Z - feet.Z));
            return (d ?? BlockFacing.NORTH).Opposite.Code;
        }

        /// <summary>bedspot: where the bed would go, at once.</summary>
        string BedSpotOrder(JObject o)
        {
            BlockPos feet, head;
            string why;
            if (!FindBedSpot(o, out feet, out head, out why)) throw new TaskFail(why);
            string mat = BedToSet((string)o["what"]);
            return "a bed: feet at " + P(feet) + ", head at " + P(head) + " (to the " + BlockFacing.FromNormal(new Vec3i(head.X - feet.X, 0, head.Z - feet.Z)).Code
                + ")" + (mat == null ? "; no bed in my bag" : "; my bed: " + mat);
        }

        /// <summary>putbed: a bed from the bag onto the place found.</summary>
        IEnumerable<object> PutBedSkill(JObject o)
        {
            NeedBot();
            string mat = BedToSet((string)o["what"]);
            if (mat == null) throw new TaskFail("no bed in my bag or hands (" + CarriedText() + ")");
            BlockPos feet, head;
            string why;
            if (!FindBedSpot(o, out feet, out head, out why)) throw new TaskFail(why);
            var outcome = new string[3];
            foreach (object s in PutBed(head, feet, mat, BedSide(feet, head), ForPlayer(o), outcome)) yield return s;
            if (outcome[2] == null) throw new TaskFail("bed: " + (outcome[0] ?? "not set"));
            if (outcome[2].StartsWith("placed") && !(sapi.World.BlockAccessor.GetBlockEntity(head) is BlockEntityBed))
                throw new TaskFail("bed: set, but no bed stands at " + P(head));
            job.Status = "bed: " + outcome[2] + ", feet at " + P(feet) + " (" + mat + ")";
        }
    }
}
