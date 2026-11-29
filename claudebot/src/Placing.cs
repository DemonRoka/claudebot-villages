using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Building to a plan, the other half of dig: blocks set as named (planks-pine-ud, stairs-pine-up-east-free...)
    /// and things laid on the ground the way a player puts them down with Shift (stacks of firewood or bricks, ingots,
    /// bowls, pots...). Claude plans the cells from what scan shows; place puts them one by one, from below, within
    /// reach, never into anyone, with what the bag or the chests nearby hold. New shapes need no new code.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>What a plan puts into a cell: exactly this block (Block), or whatever the matching bag stack is.</summary>
        class PlaceKind
        {
            public string Name;
            public Block Block;
            public System.Func<ItemStack, bool> Match;
        }

        /// <summary>
        /// For a piece that only turns (a roofing piece, stairs, a log): any side of it does — 19.10 e316 Твердислав, «ran
        /// out of slantedroofing-thatch-north-free», and his craft of that very code: «no recipe»; the game crafts it facing
        /// east, and the build turns it as it sets it.
        /// </summary>
        static string TurnHint(PlaceKind kind)
        {
            Block b = kind == null ? null : kind.Block;
            if (b == null || b.Variant == null) return "";
            foreach (var kv in b.Variant)
                if (Array.IndexOf(TurningVariants, kv.Key) >= 0)
                    return " — any side of it does: the piece as crafted (another " + kv.Key + ") is turned as it is set";
            return "";
        }

        PlaceKind KindOf(string what)
        {
            var k = new PlaceKind { Name = what };
            var loc = new AssetLocation(what.Contains(":") ? what : "game:" + what);
            Block b = sapi.World.GetBlock(loc);
            if (b != null && b.Id != 0)
            {
                // What a player holds to set it: the block itself or what it drops (stairs or logs turned any way).
                var forms = new List<CollectibleObject> { b };
                // Bloomery parts drop only some of their bricks when dismantled.
                // A loose brick is not a placeable furnace (8 + 4 must be crafted).
                if (b.Drops != null && !(b is BlockBloomery) && b.Code.Path != "bloomerychimney")
                {
                    // A block that drops itself and something more drops what it held (a filled torch holder: the holder
                    // and its torch): the extra is not the block — a torch in the bag is no torch holder.
                    bool self = false;
                    foreach (BlockDropItemStack d in b.Drops)
                    {
                        if (d != null && d.ResolvedItemstack != null && d.ResolvedItemstack.Collectible.FirstCodePart() == b.FirstCodePart()) self = true;
                    }
                    foreach (BlockDropItemStack d in b.Drops)
                    {
                        if (d == null || d.ResolvedItemstack == null) continue;
                        if (self && b.Drops.Length > 1 && d.ResolvedItemstack.Collectible.FirstCodePart() != b.FirstCodePart()) continue;
                        forms.Add(d.ResolvedItemstack.Collectible);
                    }
                }
                if (b is BlockBaseDoor && b.EntityClass == null)
                {
                    // A gate drops itself turned north and closed (its GetDrops, not its Drops): that is what the bag holds.
                    ItemStack[] got = b.GetDrops(sapi.World, bot.ServerPos.AsBlockPos, null);
                    if (got != null) foreach (ItemStack d in got) if (d != null) forms.Add(d.Collectible);
                }
                k.Block = b;
                // The same block turned another way is the same thing in the bag: a roofing piece is crafted facing east
                // and set facing any side, a ridge crafted ns and set we (only the turning variants may differ).
                // A torch: lit or not, the same torch (16.11 «Проба» e182: a plan's torch-basic-lit-west, the bag's unlit
                // torch not taken, «craft torch-basic-lit» — no recipe; a player sets the unlit one and lights it).
                // A torch holder: empty or filled, the same holder (the game drops it empty, a player puts the torch in).
                k.Match = st => st != null && (forms.Contains(st.Collectible) || SameButTurned(st.Collectible as Block, b)
                    || SameTorch(st.Collectible as Block, b) || SameHolder(st.Collectible as Block, b));
                return k;
            }
            Item it = sapi.World.GetItem(loc);
            if (it != null) k.Match = st => st != null && st.Collectible == it;
            else k.Match = Matcher(what);
            return k;
        }

        /// <summary>
        /// Whether the block in a cell is the planned one already, but for what the world did to it since: snow fell on it
        /// (1.22 roofing, slabs, stairs, fences, gates and stone paths turn into their «cover: snow» variant), a fence joined
        /// its neighbours (its «type»), a gate was opened. Taken for something in the way, it was dug out under replace=true
        /// and set again — to snow over again (15.10, the first snow: every roof piece of every finished building).
        /// </summary>
        static bool BuiltAlready(Block there, Block planned)
        {
            if (there == null || planned == null || there.Id == 0) return false;
            if (there.Id == planned.Id) return true;
            if (there.Code == null || planned.Code == null || there.Code.Domain != planned.Code.Domain
                || there.FirstCodePart() != planned.FirstCodePart()) return false;
            if (there.Variant == null || planned.Variant == null || there.Variant.Count != planned.Variant.Count) return false;
            bool fence = planned is BlockFence, gate = planned is BlockBaseDoor && planned.EntityClass == null;
            // A torch (any thing hung on a wall or stood on the floor, BlockGroundAndSideAttachable) faces the way the game
            // turned it by the wall it hangs on, and burns out in two days: there it is, whichever way, lit or not (e182).
            // So does a lantern (OmniAttachable) and a thing hung on a wall at its back (a shelf, a toolrack: HorizontalAttachable);
            // a torch holder is there empty or filled.
            int how;
            string hung = HangVariant(planned, out how);
            bool torch = planned is BlockTorch || planned is BlockTorchHolder;
            foreach (var kv in planned.Variant)
            {
                if (kv.Key == "cover" || fence && kv.Key == "type" || gate && kv.Key == "state"
                    || hung != null && kv.Key == hung || torch && kv.Key == "state") continue;
                string other;
                if (!there.Variant.TryGetValue(kv.Key, out other) || other != kv.Value) return false;
            }
            return true;
        }

        /// <summary>The same kind of torch, lit or unlit (a burned-out one lights no more), turned any way.</summary>
        static bool SameTorch(Block a, Block planned)
        {
            if (!(a is BlockTorch) || !(planned is BlockTorch) || a.FirstCodePart() != planned.FirstCodePart()) return false;
            string ta, tp, sa;
            if (a.Variant == null || planned.Variant == null) return false;
            if (!a.Variant.TryGetValue("type", out ta) || !planned.Variant.TryGetValue("type", out tp) || ta != tp) return false;
            return a.Variant.TryGetValue("state", out sa) && (sa == "lit" || sa == "extinct");
        }

        /// <summary>The same torch holder (its metal alike), empty or filled, turned any way.</summary>
        static bool SameHolder(Block a, Block planned)
        {
            if (!(a is BlockTorchHolder) || !(planned is BlockTorchHolder) || a.Variant == null || planned.Variant == null) return false;
            string ma, mp;
            return a.Variant.TryGetValue("material", out ma) && planned.Variant.TryGetValue("material", out mp) && ma == mp;
        }

        /// <summary>
        /// The variant the game itself picks by where a thing is hung, and how (out how): 1 — the clicked face, the thing held
        /// by the block behind it (a torch: BlockGroundAndSideAttachable «orientation»; a lantern or an oil lamp: OmniAttachable,
        /// its facingCode «position»/«orientation», «down» under a ceiling); 2 — the wall at its back, the code's last part
        /// (a shelf, a toolrack, a torch holder, a painting: HorizontalAttachable «side», «the suffix is the wall»). Null: a
        /// block set as the plan names it.
        /// </summary>
        static string HangVariant(Block b, out int how)
        {
            how = 0;
            if (b == null || b.Variant == null) return null;
            string key = null;
            if (b is BlockGroundAndSideAttachable) { key = "orientation"; how = 1; }
            else
            {
                BlockBehaviorOmniAttachable omni = b.GetBehavior<BlockBehaviorOmniAttachable>();
                if (omni != null) { key = omni.facingCode ?? "orientation"; how = 1; }
                else if (b.GetBehavior<BlockBehaviorHorizontalAttachable>() != null)
                {
                    // The game reads the wall off the code's last part (CanBlockStay): a shelf's «side», a torch holder's
                    // «horizontalorientation» (its group named by the properties file it loads).
                    string last = b.LastCodePart();
                    foreach (var kv in b.Variant)
                        if (kv.Value == last && BlockFacing.FromCode(last) != null) key = kv.Key;
                    how = 2;
                }
            }
            if (key == null || !b.Variant.ContainsKey(key)) { how = 0; return null; }
            return key;
        }

        /// <summary>The face area a hung thing takes of the block holding it (the behaviour's own attachmentAreas, private).</summary>
        static Cuboidi AttachArea(Block b, string side)
        {
            foreach (BlockBehavior bh in b.BlockBehaviors ?? new BlockBehavior[0])
            {
                if (!(bh is BlockBehaviorOmniAttachable) && !(bh is BlockBehaviorHorizontalAttachable)) continue;
                var fi = bh.GetType().GetField("attachmentAreas", System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance);
                var areas = fi == null ? null : fi.GetValue(bh) as System.Collections.IDictionary;
                if (areas != null && areas.Contains(side)) return areas[side] as Cuboidi;
            }
            return null;
        }

        /// <summary>
        /// Which way a thing hung on a wall goes at p, as a player sets it by clicking the face of the wall next to the cell.
        /// A torch, a lantern, an oil lamp (HangVariant 1): the game turns it facing away from that wall (TryAttachTo: the
        /// variant = the clicked face, held by the block at p + face.Opposite, benchmark orientation_rules.json). A shelf,
        /// a toolrack, a torch holder (2): the variant is the wall itself, at p + side. The plan's side first; a plan that
        /// named the other one (the meeting hall's six torches, 16.11 e182) gets the opposite; then any wall round it,
        /// then the floor (and a lantern under a ceiling). The plan's own wall not built yet (a cell of the plan still
        /// open): null — it waits for it rather than going onto another wall. Null too: nothing there yet to hold it.
        /// </summary>
        Block HangSide(Block b, BlockPos p, HashSet<long> open = null)
        {
            int how;
            string key = HangVariant(b, out how);
            string o;
            if (key == null || !b.Variant.TryGetValue(key, out o)) return b;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var order = new List<string> { o };
            BlockFacing f = BlockFacing.FromCode(o);
            if (f != null && open != null)
            {
                BlockPos own = how == 2 ? p.AddCopy(f) : p.AddCopy(f.Opposite);
                if (open.Contains(Key(own)) && !own.Equals(p)) return null;
            }
            if (f != null && f.IsHorizontal) order.Add(f.Opposite.Code);
            foreach (BlockFacing h in BlockFacing.HORIZONTALS) if (!order.Contains(h.Code)) order.Add(h.Code);
            if (how == 1)
            {
                if (!order.Contains("up")) order.Add("up");
                if (!order.Contains("down")) order.Add("down");
            }
            foreach (string side in order)
            {
                BlockFacing face = BlockFacing.FromCode(side);
                if (face == null) continue;
                Block v = sapi.World.GetBlock(b.CodeWithVariant(key, side));
                if (v == null || v.Id == 0) continue;
                BlockPos sup = how == 2 ? p.AddCopy(face) : p.AddCopy(face.Opposite);
                BlockFacing on = how == 2 ? face.Opposite : face;
                if (ba.GetBlock(sup).CanAttachBlockAt(ba, v, sup, on, AttachArea(v, side))) return v;
            }
            return null;
        }

        /// <summary>
        /// An unlit torch just set where the plan wants a lit one: lit as a player lights it — a lit torch held to it
        /// (catches at once), else the firestarter (catches one time in four, worn when it catches; BlockTorch is
        /// IIgnitable: OnTryIgniteBlockOver sets the lit one). Nothing to light it with: it stays unlit, said in note[0].
        /// </summary>
        IEnumerable<object> LightSetTorch(BlockPos p, string[] note)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            ItemSlot igniter = null;
            bool torch = false;
            if (!bot.LeftHandItemSlot.Empty && IsLitTorch(bot.LeftHandItemSlot.Itemstack)) { igniter = bot.LeftHandItemSlot; torch = true; }
            else if (Equip(IsLitTorch)) { igniter = bot.RightHandItemSlot; torch = true; }
            else if (Equip(Matcher("firestarter"))) igniter = bot.RightHandItemSlot;
            if (igniter == null)
            {
                note[0] = "the torch at " + P(p) + " is set unlit: nothing to light it with (a firestarter or a lit torch)";
                yield break;
            }
            for (int attempt = 0; attempt < 16; attempt++)
            {
                var ig = ba.GetBlock(p) as IIgnitable;
                if (!(ba.GetBlock(p) is BlockTorch) || ig == null || !((BlockTorch)ba.GetBlock(p)).IsExtinct) yield break;
                FaceTowards(new Vec3d(p.X + 0.5, p.Y + 0.4, p.Z + 0.5));
                PlayAnim(torch ? "interactstatic" : "startfire", 4f);
                if (!torch) sapi.World.PlaySoundAt(HandDrillSound, bot, null, false, 16, 1f);
                yield return torch ? 1.2 : 3.2;
                StopAnim(torch ? "interactstatic" : "startfire");
                if (igniter.Empty) break;
                if (!torch)
                {
                    if (sapi.World.Rand.NextDouble() > 0.25) continue;
                    igniter.Itemstack.Collectible.DamageItem(sapi.World, bot, igniter);
                    igniter.MarkDirty();
                }
                EnumHandling h = EnumHandling.PassThrough;
                ig.OnTryIgniteBlockOver(bot, p, torch ? 1.2f : 3.2f, ref h);
                sapi.World.PlaySoundAt(TorchIgniteSound, p, 0, null);
                SyncGear();
                yield break;
            }
            note[0] = "the torch at " + P(p) + " would not catch: it stays unlit";
        }

        static GroundStorageProperties LayProps(ItemStack st)
        {
            if (st == null) return null;
            CollectibleBehaviorGroundStorable gs = st.Collectible.GetBehavior<CollectibleBehaviorGroundStorable>();
            return gs == null ? null : gs.StorageProps;
        }

        static int LayCapacity(GroundStorageProperties p)
        {
            switch (p.Layout)
            {
                case EnumGroundStorageLayout.SingleCenter: return 1;
                case EnumGroundStorageLayout.Halves: return 2;
                case EnumGroundStorageLayout.WallHalves: return 2;
                case EnumGroundStorageLayout.Quadrants: return 4;
                case EnumGroundStorageLayout.Messy12: return 12;
                case EnumGroundStorageLayout.Stacking: return Math.Max(1, p.StackingCapacity);
            }
            return 1;
        }

        /// <summary>How many to lay in one cell: n=, else as many as the layout holds (a full stack).</summary>
        static int LayTarget(GroundStorageProperties p, int? n)
        {
            int cap = LayCapacity(p);
            return n.HasValue ? Math.Max(1, Math.Min(cap, n.Value)) : cap;
        }

        /// <summary>Blocks a plan must not set one cell at a time: doors, beds and other things of several cells.</summary>
        string NotForPlans(Block b)
        {
            if (b.HasBehavior("Unplaceable", sapi.ClassRegistry)) return b.Code.ToShortString() + " cannot be placed";
            // Gates of fences and wattle (BlockBaseDoor without a block entity) are one block each: set like any other
            // (11.10: pens and gardens need them); doors with their entity go up through a plan's "door".
            bool door = b.Code.Path.StartsWith("door") || (b is BlockBaseDoor && b.EntityClass != null);
            if (b.BlockEntityBehaviors != null)
            {
                foreach (BlockEntityBehaviorType t in b.BlockEntityBehaviors)
                {
                    if (t != null && t.Name != null && t.Name.Contains("Door")) door = true;
                }
            }
            // A chest of two cells (trunk-<side>) is set as the game sets it, its other cell checked first (MultiCells,
            // PlaceOne); other things of several cells still go up by hand.
            if (door || b is BlockBed || (b.HasBehavior("Multiblock", sapi.ClassRegistry) && !(b is BlockGenericTypedContainer)))
                return b.Code.ToShortString() + " takes more than one cell: " + (door ? "a door goes into a doorway with putdoor (it finds the doorway)"
                    : b is BlockBed ? "a bed goes into a room with putbed (it finds the place)" : "that one goes up by hand");
            return null;
        }

        /// <summary>
        /// The other cells a block of several cells takes when set at p (the game's BlockBehaviorMultiblock): a trunk-<side>
        /// two — east +z, north +x, west −z, south −x (benchmark orientation_rules.json). Empty for a block of one cell.
        /// </summary>
        List<BlockPos> MultiCells(Block b, BlockPos p)
        {
            var cells = new List<BlockPos>();
            BlockBehaviorMultiblock mb = b == null ? null : b.GetBehavior<BlockBehaviorMultiblock>();
            if (mb == null) return cells;
            mb.IterateOverEach(p, c =>
            {
                if (!c.Equals(p)) cells.Add(c.Copy());
                return true;
            });
            return cells;
        }

        /// <summary>
        /// The angle the game gives a typed container's model from the one who sets it (BlockGenericTypedContainer.DoPlaceBlock,
        /// the setter in front of it): a trunk's front is opposite its side — north 0, east −90°, south 180°, west 90°.
        /// </summary>
        static float SideMeshAngle(string side)
        {
            switch (side)
            {
                case "east": return -(float)Math.PI / 2f;
                case "south": return (float)Math.PI;
                case "west": return (float)Math.PI / 2f;
            }
            return 0f;
        }

        /// <summary>Whether a creature's body (its collision box where it stands) reaches into the cell.</summary>
        static bool BodyIn(Entity e, BlockPos p)
        {
            if (e == null) return false;
            Cuboidf b = e.CollisionBox;
            double x = e.ServerPos.X, y = e.ServerPos.Y, z = e.ServerPos.Z;
            return x + b.X1 < p.X + 1 && x + b.X2 > p.X && y + b.Y1 < p.Y + 0.99 && y + b.Y2 > p.Y && z + b.Z1 < p.Z + 1 && z + b.Z2 > p.Z;
        }

        /// <summary>The bot, a player, another bot or a creature in that cell: nothing is put down there then.</summary>
        bool AnyoneIn(BlockPos p)
        {
            if (BodyIn(bot, p)) return true;
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
            {
                if (pl.Entity != null && BodyIn(pl.Entity, p)) return true;
            }
            // Another bot, an animal (12.10: four bots laid one road by turns, and one of them set a block into the cell
            // where Ждана stood: she was walled into the road).
            foreach (Entity e in sapi.World.GetEntitiesAround(new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5), 2.5f, 3f, x => x is EntityAgent && x.Alive && x != bot))
            {
                if (BodyIn(e, p)) return true;
            }
            return false;
        }

        /// <summary>
        /// Near enough to set a block of a plan (PlaceReach): no step when it reaches from where it stands (at a player's
        /// 4.5 the bot walked up to every cell and circled by the hut's walls for those up high or across), else towards
        /// the cell until it does.
        /// </summary>
        IEnumerable<object> ReachToPlace(BlockPos pos)
        {
            var c = new Vec3d(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5);
            if (EyeAt(bot.ServerPos.XYZ).DistanceTo(c) <= PlaceReach - 0.5) yield break;
            string fail = null;
            IEnumerator<object> walk = WalkTo(new Vec3d(pos.X + 0.5, pos.Y, pos.Z + 0.5), PlaceReach - 3).GetEnumerator();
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
            }
            if (fail != null && EyeAt(bot.ServerPos.XYZ).DistanceTo(c) > PlaceReach) throw new TaskFail(fail);
        }

        /// <summary>
        /// Out of a cell that is to be filled, to where a player would stand for it: a free spot within reach of it
        /// that is not itself still to be filled (so the bot does not wall itself in), the nearest one there is a way to.
        /// </summary>
        IEnumerable<object> MoveOutOf(BlockPos p, HashSet<long> open)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d me = bot.ServerPos.XYZ;
            var centre = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
            BlockPos best = null;
            double bestD = double.MaxValue;
            for (int dx = -3; dx <= 3; dx++)
            {
                for (int dz = -3; dz <= 3; dz++)
                {
                    for (int dy = -1; dy <= 2; dy++)
                    {
                        var f = new BlockPos(p.X + dx, p.Y + dy, p.Z + dz, 0);
                        if (dx == 0 && dz == 0 || !Standable(f)) continue;
                        if (EyeAt(new Vec3d(f.X + 0.5, f.Y, f.Z + 0.5)).DistanceTo(centre) > Reach - 0.5) continue;
                        double d = Sq(f.X + 0.5 - me.X) + Sq(f.Y - me.Y) * 2 + Sq(f.Z + 0.5 - me.Z);
                        if (open != null && (open.Contains(Key(f)) || open.Contains(Key(f.UpCopy())))) d += 100;   // a cell still to be filled: last resort
                        if (d < bestD)
                        {
                            bestD = d;
                            best = f;
                        }
                    }
                }
            }
            if (best == null) yield break;
            IEnumerator<object> walk = WalkTo(new Vec3d(best.X + 0.5, best.Y, best.Z + 0.5), 0.4, 8).GetEnumerator();
            var mid = new Vec3d(best.X + 0.5, best.Y, best.Z + 0.5);
            while (true)
            {
                try
                {
                    if (!walk.MoveNext()) break;
                }
                catch (TaskFail)
                {
                    break;
                }
                yield return walk.Current;
            }
            // The last bit to the middle of the cell, so the body is clear of the one being filled.
            var ok = new bool[1];
            foreach (object s in StepTo(mid, 0.1, 2, ok)) yield return s;
        }

        // Why the last GatherSome stopped short with the thing lying there: a full bag with nothing to put down, else null.
        string bagFull;

        /// <summary>
        /// Gets up to n of what into the bag, as a player looks for it: lying on the ground nearby first, then the chests
        /// within 16 m, trip after trip; got[0] says how many came.
        /// </summary>
        IEnumerable<object> GatherSome(System.Func<ItemStack, bool> match, int n, int[] got)
        {
            int start = CountCarried(match);
            bagFull = null;
            foreach (EntityItem ei in GroundItems(bot.ServerPos.XYZ, 16, match))
            {
                if (CountCarried(match) - start >= n) break;
                if (ei.ServerPos.Y > bot.ServerPos.Y + 2.5) continue;
                bool full = false;
                // The first thing needed is made room for (a full bag puts something else down); more than that is not.
                IEnumerator<object> take = (CountCarried(match) == start ? PickUpNeeded(ei, match) : PickUp(ei)).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!take.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        full = f.Message.StartsWith("my bag is full");
                        if (full) bagFull = f.Message;
                        break;
                    }
                    yield return take.Current;
                }
                if (full) break;
            }
            for (int tries = 0; tries < 8 && CountCarried(match) - start < n; tries++)
            {
                BlockPos chest = NearestContainerWith(bot.ServerPos.XYZ, 16, match);
                if (chest == null) break;
                int had = CountCarried(match);
                IEnumerator<object> take = TakeFrom(chest, match, n - (had - start), false).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!take.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        break;
                    }
                    yield return take.Current;
                }
                if (CountCarried(match) == had) break;                  // the bag is full, or the chest would not give
            }
            got[0] = CountCarried(match) - start;
        }

        /// <summary>
        /// Places to a plan: cells=[[x,y,z],...] in the order given ([x,y,z,"code"] for a cell of its own kind), or
        /// box=[x1,y1,z1,x2,y2,z2] from the bottom layer up, each layer from the corner nearest the bot. what= a block
        /// (an exact code sets exactly that variant: stairs-pine-up-east-free) or a thing to lay down (firewood,
        /// ingot-copper, bowl...): things with a ground layout are laid, other blocks set; lay=true/false overrides.
        /// n= how many to lay in a cell (a full stack by default). replace=true digs out what is in the way first
        /// (only=/keep= as for dig) and picks up what falls before filling the cell. Supplies: the bag, then the
        /// chests within 16 m.
        /// </summary>
        // What the last PlaceSkill left: cells not laid, and cells skipped for something in the way (not another's claim) —
        // what `build plan=` reads to tell a building that stands from one that stopped short (Housing.cs PlanSkill).
        int lastPlaceLeft = -1, lastPlaceBlocked, lastPlaceStand;
        List<string> lastPlaceBlockedAt = new List<string>();      // «x y z what-is-there» of those cells
        // What went out of the hands onto piles in the last PlaceSkill, a cell short or not ({"x y z": [code, n]}): a pile
        // topped up with the last few in the bag is «short», never «placed», and «placed 0 of 1 … I ran out» hid them (24.11
        // «Тест-100» e6: hundreds of sticks just handed over went onto the yards' piles, the receivers «в сумке пусто»).
        Dictionary<string, KeyValuePair<string, int>> layLaid = new Dictionary<string, KeyValuePair<string, int>>();

        IEnumerable<object> PlaceSkill(JObject o)
        {
            // A plan file (house.py writes them): its cells, then its door and bed (Housing.cs).
            if (o["plan"] != null)
            {
                foreach (object s in PlanSkill(o)) yield return s;
                yield break;
            }
            string defWhat = (string)o["what"];
            var plan = new List<BlockPos>();
            var planWhat = new List<string>();
            // [x,y,z,"code","fill"]: a cell that only has to be filled (a hole under a road): any solid ground there will do.
            var anyGround = new HashSet<long>();
            var cells = o["cells"] as JArray;
            if (cells != null)
            {
                foreach (JToken t in cells)
                {
                    var c = t as JArray;
                    if (c == null || c.Count < 3) throw new TaskFail("cells=[[x,y,z],...], or [[x,y,z,\"code\"],...] for a cell of its own kind");
                    plan.Add(new BlockPos((int)c[0], (int)c[1], (int)c[2], 0));
                    planWhat.Add(c.Count > 3 ? (string)c[3] : defWhat);
                    if (c.Count > 4 && (string)c[4] == "fill") anyGround.Add(Key(plan[plan.Count - 1]));
                }
            }
            else
            {
                int[] b = BoxArg(o, "box");
                if (b == null) throw new TaskFail("where? cells=[[x,y,z],...] in order, or box=[x1,y1,z1,x2,y2,z2]");
                long count = (long)(b[3] - b[0] + 1) * (b[4] - b[1] + 1) * (b[5] - b[2] + 1);
                if (count > 4096) throw new TaskFail("the box has " + count + " cells, at most 4096");
                int rows = b[5] - b[2] + 1, width = b[3] - b[0] + 1, line = 0;
                Vec3d me = bot.ServerPos.XYZ;
                bool flipX = Math.Abs(me.X - b[3] - 0.5) < Math.Abs(me.X - b[0] - 0.5);
                bool flipZ = Math.Abs(me.Z - b[5] - 0.5) < Math.Abs(me.Z - b[2] - 0.5);
                // From the bottom up, every layer standing on the one below; each layer from where the last ended.
                for (int y = b[1]; y <= b[4]; y++)
                {
                    for (int zi = 0; zi < rows; zi++)
                    {
                        int z = ((y - b[1]) % 2 == 0) != flipZ ? b[2] + zi : b[5] - zi;
                        bool back = (line++ % 2 == 1) != flipX;
                        for (int i = 0; i < width; i++)
                        {
                            plan.Add(new BlockPos(back ? b[3] - i : b[0] + i, y, z, 0));
                            planWhat.Add(defWhat);
                        }
                    }
                }
            }
            if (plan.Count == 0) throw new TaskFail("the plan is empty");
            if (plan.Count > 4096) throw new TaskFail("the plan has " + plan.Count + " cells, at most 4096");
            var kinds = new Dictionary<string, PlaceKind>();
            foreach (string w in planWhat)
            {
                if (string.IsNullOrEmpty(w)) throw new TaskFail("what to put there? what=planks-pine-ud, firewood, ingot-copper...");
                if (!kinds.ContainsKey(w)) kinds[w] = KindOf(w);
            }
            // Unloaded columns read as air. Load the actual cells and their support neighbours before
            // deciding what is already built, fetching ingredients, or recording loose items to preserve.
            int cs = GlobalConstants.ChunkSize;
            var columns = new Dictionary<long, int[]>();
            foreach (BlockPos p in plan)
            {
                for (int cx = (int)Math.Floor((p.X - 1.0) / cs); cx <= (int)Math.Floor((p.X + 1.0) / cs); cx++)
                {
                    for (int cz = (int)Math.Floor((p.Z - 1.0) / cs); cz <= (int)Math.Floor((p.Z + 1.0) / cs); cz++)
                    {
                        columns[((long)cx << 32) ^ (uint)cz] = new[] { cx * cs, cz * cs };
                        if (columns.Count > 128) throw new TaskFail("the build spans more than 128 chunk columns; split it into smaller plans");
                    }
                }
            }
            System.Func<int> load = () =>
            {
                int missing = 0;
                foreach (int[] c in columns.Values) missing += LoadArea(c[0], c[1], c[0], c[1]);
                return missing;
            };
            for (int attempt = 0; attempt < 40 && load() > 0; attempt++) yield return 0.25;
            if (load() > 0) throw new TaskFail("the building site is not loaded yet; build again after its columns finish loading");
            bool? layArg = (bool?)o["lay"];
            int? nArg = (int?)o["n"];
            bool replace = (bool?)o["replace"] ?? false;
            bool beside = (bool?)o["beside"] ?? false;       // dig what is in the way from the cell next to it (a road)
            System.Func<Block, bool> only = o["only"] == null ? null : BlockMatcher((string)o["only"]);
            System.Func<Block, bool> keep = o["keep"] == null ? null : BlockMatcher((string)o["keep"]);
            string forPlayer = ForPlayer(o);
            // Where the work is: what replace digs out falls there and is the bot's to pick up.
            double mx = 0, my = 0, mz = 0;
            foreach (BlockPos p in plan)
            {
                mx += p.X;
                my += p.Y;
                mz += p.Z;
            }
            var mid = new Vec3d(mx / plan.Count + 0.5, my / plan.Count + 0.5, mz / plan.Count + 0.5);
            int span = 4;
            foreach (BlockPos p in plan) span = Math.Max(span, (int)Math.Ceiling(Math.Sqrt(Sq(p.X + 0.5 - mid.X) + Sq(p.Y + 0.5 - mid.Y) + Sq(p.Z + 0.5 - mid.Z))) + 4);
            HashSet<long> lying = LyingAround(mid, span);
            int placed = 0, already = 0, skipped = 0;
            layLaid.Clear();
            var note = new Dictionary<int, string>();             // why a cell is not (fully) done, the last word on it
            string stopped = null;
            var pending = new List<int>();
            for (int i = 0; i < plan.Count; i++) pending.Add(i);
            // A cell waits while the planned cell under it is not done yet (soil still to be dug out of it, say):
            // filled over, it could never be reached again.
            var open = new HashSet<long>();
            foreach (BlockPos p in plan) open.Add(Key(p));
            // A thing run out of holds back its own cells, not the whole plan: the others it has are laid meanwhile (18.11
            // «Проба» e214: a coop's 3 stone path cells came first, «I ran out of stonepath-free» stopped it there with 10
            // granite cobble and 32 logs in the bag for its other cells — «placed 0 of 66» three times, the coop not begun).
            var outOf = new Dictionary<string, string>();          // the plan's word → why there is none of it
            int blocked = 0;                                       // cells skipped for something in the way (not a claim)
            var blockedAt = new List<string>();
            for (int pass = 0; pass < 3 && pending.Count > 0 && stopped == null; pass++)
            {
                var later = new List<int>();
                int placedBefore = placed, openBefore = open.Count;
                for (int j = 0; j < pending.Count; j++)
                {
                    int i = pending[j];
                    if (stopped != null)
                    {
                        later.Add(i);
                        continue;
                    }
                    if (open.Contains(Key(plan[i].DownCopy())))
                    {
                        later.Add(i);
                        note[i] = "waits for the cell under it";
                        continue;
                    }
                    if (anyGround.Contains(Key(plan[i])))
                    {
                        Block filled = sapi.World.BlockAccessor.GetBlock(plan[i], BlockLayersAccess.Solid);
                        if (filled.Id != 0 && filled.Replaceable < 6000)
                        {
                            open.Remove(Key(plan[i]));
                            already++;
                            note.Remove(i);
                            continue;
                        }
                    }
                    if (outOf.ContainsKey(planWhat[i]))
                    {
                        later.Add(i);
                        note[i] = "no " + kinds[planWhat[i]].Name;
                        continue;
                    }
                    int sameLeft = 0;
                    for (int k = j; k < pending.Count; k++) if (planWhat[pending[k]] == planWhat[i]) sameLeft++;
                    var outcome = new string[4];
                    foreach (object s in PlaceOne(plan[i], kinds[planWhat[i]], layArg, nArg, replace, only, keep, forPlayer, lying, sameLeft, open, outcome, beside)) yield return s;
                    if (outcome[1] != null)
                    {
                        if (outcome[3] == "out") outOf[planWhat[i]] = outcome[1];
                        else stopped = outcome[1];
                    }
                    if (outcome[2] != null) open.Remove(Key(plan[i]));
                    if (outcome[2] == "placed")
                    {
                        placed++;
                        if (placed % 5 == 0) Progress("placed " + placed + " of " + plan.Count);
                    }
                    else if (outcome[2] == "already") already++;
                    else if (outcome[2] == "skip")
                    {
                        skipped++;
                        if (outcome[3] != "claim")
                        {
                            blocked++;
                            Block there = sapi.World.BlockAccessor.GetBlock(plan[i], BlockLayersAccess.Solid);
                            blockedAt.Add(plan[i].X + " " + plan[i].Y + " " + plan[i].Z + " " + (there.Id != 0 ? there.Code.ToShortString() : "a pile"));
                        }
                    }
                    else later.Add(i);
                    if (outcome[0] != null) note[i] = outcome[0];
                    else note.Remove(i);
                }
                pending = later;
                // A whole pass without progress — none placed and none found standing that cells above it waited for
                // (18.10 e238: the logs set under hut-17214's top rows came last in its plan, the rows waited for them in
                // the first pass, found them there already, and the build gave up before a second: «12 left» for hours).
                if (placed == placedBefore && open.Count == openBefore) break;
            }
            if (stopped == null && outOf.Count > 0)
            {
                var lacks = new List<string>();
                foreach (string w in outOf.Values) if (!lacks.Contains(w)) lacks.Add(w);
                stopped = string.Join("; ", lacks.ToArray());
            }
            lastPlaceLeft = pending.Count;
            lastPlaceBlocked = blocked;
            lastPlaceBlockedAt = blockedAt;
            lastPlaceStand = placed + already;
            if (replace)
            {
                var swept = new string[2];
                foreach (object s in SweepUp(lying, mid, span, swept)) yield return s;
            }
            var notes = new List<string>();
            foreach (KeyValuePair<int, string> kv in note)
            {
                if (notes.Count < 4 && !notes.Contains(kv.Value)) notes.Add(kv.Value);
            }
            string msg = "placed " + placed + " of " + plan.Count;
            if (already > 0) msg += ", " + already + " were there already";
            if (skipped > 0) msg += ", " + skipped + " not mine to fill";
            if (pending.Count > 0) msg += ", " + pending.Count + " left";
            if (layLaid.Count > 0)
            {
                var laidWords = new List<string>();
                int laidAll = 0;
                foreach (var kv in layLaid)
                {
                    laidAll += kv.Value.Value;
                    if (laidWords.Count < 4) laidWords.Add(kv.Value.Value + " " + kv.Value.Key + " at " + kv.Key);
                }
                msg += "; laid " + laidAll + " from the bag onto piles: " + string.Join(", ", laidWords.ToArray());
            }
            if (stopped != null) msg += "; stopped: " + stopped;
            if (notes.Count > 0) msg += " (" + string.Join("; ", notes.ToArray()) + ")";
            if (pending.Count > 0) msg += "; " + LeftCells(plan, planWhat, pending, note);
            if (pending.Count > 0) msg += StillNeeded(planWhat, pending, kinds);
            job.Status = msg + "; " + CarriedText();
            if (placed == 0 && already == 0) throw new TaskFail(msg);
        }

        /// <summary>
        /// How many more of each thing the cells left take than the bag holds, a piece turned any way counted as one thing
        /// (01.11 Железный Брод №27: Будимир's roof stopped at «I ran out of slantedroofing-thatch-south-free» after the 8
        /// crafted had gone into it, turned; the goal crafted a batch of 8 again, the roof takes 26 of them and 17 halves,
        /// ridges and ends). Words, then a tail for the code that crafts them: «; need=slantedroofing-thatch:26,
        /// slantedroofingridge-thatch:7» — the piece's code without its side and cover (any of those crafted does), or the
        /// plan's own word for a thing laid; nothing when the bag holds enough. The chests nearby are not counted.
        /// </summary>
        string StillNeeded(List<string> planWhat, List<int> pending, Dictionary<string, PlaceKind> kinds)
        {
            var order = new List<string>();
            var cells = new Dictionary<string, int>();
            var match = new Dictionary<string, PlaceKind>();
            foreach (int i in pending)
            {
                PlaceKind kind;
                if (!kinds.TryGetValue(planWhat[i], out kind)) continue;
                string piece = kind.Block != null ? PieceName(kind.Block) : planWhat[i];
                int n;
                if (!cells.TryGetValue(piece, out n))
                {
                    order.Add(piece);
                    match[piece] = kind;
                }
                cells[piece] = n + 1;
            }
            var words = new List<string>();
            var tail = new List<string>();
            foreach (string piece in order)
            {
                int short_ = cells[piece] - CountCarried(match[piece].Match);
                if (short_ <= 0) continue;
                words.Add(short_ + " " + piece);
                tail.Add(piece + ":" + short_);
            }
            if (tail.Count == 0) return "";
            return "; still needed for the cells left, beyond what my bag holds (any side of a piece does): " + string.Join(", ", words.ToArray())
                + "; need=" + string.Join(",", tail.ToArray());
        }

        /// <summary>A block's code without its turning variants (side, orientation, cover…): slantedroofing-thatch of
        /// slantedroofing-thatch-south-free — what a craft of any side of it makes.</summary>
        static string PieceName(Block b)
        {
            if (b.Variant == null || b.Variant.Count == 0) return b.Code.Path;
            var parts = new List<string> { b.FirstCodePart() };
            foreach (var kv in b.Variant)
                // A torch is crafted unlit (torch-basic-extinct-up) and lit where it hangs: «need=torch-basic-lit» had no
                // recipe (16.11 «Проба» e182, the hall's last torches).
                if (Array.IndexOf(TurningVariants, kv.Key) < 0) parts.Add(b is BlockTorch && kv.Key == "state" ? "extinct" : kv.Value);
            return string.Join("-", parts.ToArray());
        }

        /// <summary>
        /// Which cells are left, where, and why — the lowest of each column, since the ones above it wait for it (18.10
        /// e274: «12 left (waits for the cell under it)» — Твердислав looked the hut over, found no gap, and asked Богумила
        /// to show him where the logs go; the cell they waited for was nowhere in the answer).
        /// </summary>
        static string LeftCells(List<BlockPos> plan, List<string> planWhat, List<int> pending, Dictionary<int, string> note)
        {
            var left = new HashSet<long>();
            foreach (int i in pending) left.Add(Key(plan[i]));
            var roots = new List<int>();
            int waiting = 0;
            foreach (int i in pending)
            {
                if (left.Contains(Key(plan[i].DownCopy()))) { waiting++; continue; }
                roots.Add(i);
            }
            var parts = new List<string>();
            foreach (int i in roots)
            {
                if (parts.Count >= 6) break;
                BlockPos q = plan[i];
                string why;
                note.TryGetValue(i, out why);
                parts.Add(q.X + " " + q.Y + " " + q.Z + " " + planWhat[i] + (why != null ? " (" + why + ")" : ""));
            }
            return "left to do first: " + string.Join(", ", parts.ToArray()) + (roots.Count > parts.Count ? " and " + (roots.Count - parts.Count) + " more" : "")
                + (waiting > 0 ? "; " + waiting + " above them wait for them" : "");
        }

        /// <summary>
        /// One cell of a plan. outcome[0]: a note on why it is not (fully) done; outcome[1]: why the whole plan must
        /// stop; outcome[2]: "placed", "already" (it is there), "skip" (never: a claim, someone else's block) or null
        /// (try again in a later pass: nothing to set it against yet, out of reach, someone standing there).
        /// </summary>
        IEnumerable<object> PlaceOne(BlockPos p, PlaceKind kind, bool? layArg, int? nArg, bool replace, System.Func<Block, bool> only,
            System.Func<Block, bool> keep, string forPlayer, HashSet<long> lying, int cellsLeft, HashSet<long> open, string[] outcome, bool beside = false)
        {
            // Walking between distant parts of a long plan may release columns loaded by the initial survey.
            for (int attempt = 0; attempt < 40 && LoadArea(p.X - 1, p.Z - 1, p.X + 1, p.Z + 1) > 0; attempt++) yield return 0.25;
            if (LoadArea(p.X - 1, p.Z - 1, p.X + 1, p.Z + 1) > 0)
                throw new TaskFail("the building cell is not loaded yet: " + P(p));
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string why = WorkBlocked(p, forPlayer);
            if (why != null)
            {
                outcome[0] = why.Replace("may not dig", "may not build");
                outcome[2] = "skip";
                if (outcome.Length > 3) outcome[3] = "claim";       // not the builder's to fill: the building is whole without it
                yield break;
            }
            // What is there now: the very block, a stack of the same thing to top up, or something in the way.
            Block cur = ba.GetBlock(p, BlockLayersAccess.Solid);
            if (kind.Block != null && BuiltAlready(cur, kind.Block) && layArg != true)
            {
                outcome[2] = "already";
                yield break;
            }
            var gs = ba.GetBlockEntity(p) as BlockEntityGroundStorage;
            bool topUp = false;
            int mixedTarget = 0;        // a pile in quadrants holding other things too: how many in all once this kind is laid
            if (gs != null && !gs.Inventory.Empty)
            {
                ItemStack there = null;
                for (int k = 0; k < gs.Inventory.Count && there == null; k++) if (!gs.Inventory[k].Empty) there = gs.Inventory[k].Itemstack;
                int same = 0, free = 0;
                for (int k = 0; k < Math.Min(gs.Inventory.Count, 4); k++)
                {
                    if (gs.Inventory[k].Empty) free++;
                    else if (kind.Match(gs.Inventory[k].Itemstack)) same += gs.Inventory[k].StackSize;
                }
                if (there != null && kind.Match(there) && gs.StorageProps != null)
                {
                    if (gs.TotalStackSize >= LayTarget(gs.StorageProps, nArg))
                    {
                        outcome[2] = "already";
                        yield break;
                    }
                    topUp = true;
                }
                else if (there != null && gs.StorageProps != null && gs.StorageProps.Layout == EnumGroundStorageLayout.Quadrants && layArg != false)
                {
                    // A pot and bowls side by side on a table, as a player sets them (12.10: crockery set down,
                    // not carried): another kind into a free quarter of the pile.
                    int want = nArg ?? 4;
                    if (same >= want || free == 0)
                    {
                        outcome[2] = same > 0 ? "already" : "skip";
                        if (same == 0) outcome[0] = "no free quarter at " + P(p);
                        yield break;
                    }
                    topUp = true;
                    mixedTarget = gs.TotalStackSize + Math.Min(free, want - same);
                }
                else
                {
                    outcome[0] = CodeOf(there) + " lies at " + P(p);
                    outcome[2] = "skip";
                    yield break;
                }
            }
            if (!topUp && cur.Id != 0 && cur.Replaceable < 6000)
            {
                if (!replace)
                {
                    outcome[0] = P(p) + " is taken by " + cur.Code.ToShortString() + " (replace=true to dig it out first)";
                    // The ground itself, free above: «on the floor» is one higher (11.11 Демонград: Велимир set his vessel
                    // «on the floor» at the soil's own cell twice — «место занято землёй»).
                    EnumBlockMaterial mat = cur.BlockMaterial;
                    if (mat == EnumBlockMaterial.Soil || mat == EnumBlockMaterial.Gravel || mat == EnumBlockMaterial.Sand
                        || mat == EnumBlockMaterial.Stone || mat == EnumBlockMaterial.Snow || mat == EnumBlockMaterial.Ice)
                    {
                        Block above = sapi.World.BlockAccessor.GetBlock(p.UpCopy());
                        outcome[0] += "; that is the ground itself — to put it ON the ground, give y=" + (p.Y + 1)
                            + (above.Id == 0 || above.Replaceable >= 5000 ? " (free there)" : " (there: " + above.Code.ToShortString() + ")");
                    }
                    outcome[2] = "skip";
                    yield break;
                }
                string refuse = DigRefusal(p, cur, only, keep, forPlayer);
                if (refuse != null)
                {
                    outcome[0] = refuse.Length > 0 ? refuse : cur.Code.ToShortString() + " at " + P(p) + " is to stay";
                    outcome[2] = "skip";
                    yield break;
                }
                if (Occupied(p.UpCopy()) && !InCell(bot.ServerPos.XYZ, p.UpCopy()))
                {
                    outcome[0] = "someone stands on " + P(p);
                    yield break;
                }
                // What goes there, at hand before the cell is dug out: dug and then nothing to fill it with, the cell stayed a
                // hole. A road that ran out of packed earth left one at every stop, the next road went down into it, and the
                // bots fell in and were buried by the gravel sliding after them (12.10, the road to the smithy).
                if (CountCarried(kind.Match) == 0)
                {
                    var got0 = new int[1];
                    Progress("fetching " + kind.Name);
                    foreach (object s in GatherSome(kind.Match, Math.Max(1, cellsLeft) * (kind.Block != null && layArg != true ? 1 : (nArg ?? 32)), got0)) yield return s;
                    if (CountCarried(kind.Match) == 0)
                    {
                        outcome[1] = bagFull != null ? "cannot take " + kind.Name + " lying near: " + bagFull : "I ran out of " + kind.Name + " (none in my bag, on the ground or in the chests within 16 m)" + TurnHint(kind);
                        if (bagFull == null && outcome.Length > 3) outcome[3] = "out";
                        yield break;
                    }
                }
                // Beside the cell first, as a player paving a way digs the block in front of his feet: from where it stood the
                // bot dug the next cell over the one just laid, and seemed to dig that one up again (12.10).
                if (beside && HorizDist(bot.ServerPos.XYZ, new Vec3d(p.X + 0.5, p.Y, p.Z + 0.5)) > 1.7)
                {
                    IEnumerator<object> near = WalkTo(new Vec3d(p.X + 0.5, p.Y + 1, p.Z + 0.5), 1.4, 10).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!near.MoveNext()) break;
                        }
                        catch (TaskFail)
                        {
                            break;
                        }
                        yield return near.Current;
                    }
                }
                var dug = new string[2];
                foreach (object s in DigBlock(p, dug)) yield return s;
                if (dug[1] != null)
                {
                    outcome[1] = dug[1];
                    yield break;
                }
                if (ba.GetBlock(p, BlockLayersAccess.Solid).Id != 0 && ba.GetBlock(p, BlockLayersAccess.Solid).Replaceable < 6000)
                {
                    outcome[0] = dug[0] ?? "could not dig out " + P(p);
                    yield break;
                }
                // What fell out of it, before the cell fills up again.
                var swept = new string[2];
                foreach (object s in SweepUp(lying, new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5), 3, swept)) yield return s;
                if (swept[1] != null)
                {
                    outcome[1] = swept[1];
                    yield break;
                }
            }
            // The thing itself, into the hand: from the bag, else from the chests nearby.
            if (!Equip(kind.Match))
            {
                var got = new int[1];
                int want = Math.Max(1, cellsLeft) * (kind.Block != null && layArg != true ? 1 : (nArg ?? 32));
                Progress("fetching " + kind.Name);
                foreach (object s in GatherSome(kind.Match, want, got)) yield return s;
                if (!Equip(kind.Match))
                {
                    outcome[1] = bagFull != null ? "cannot take " + kind.Name + " lying near: " + bagFull : "I ran out of " + kind.Name + " (none in my bag, on the ground or in the chests within 16 m)" + TurnHint(kind);
                    if (bagFull == null && outcome.Length > 3) outcome[3] = "out";
                    yield break;
                }
            }
            ItemSlot src = bot.RightHandItemSlot;
            if (mixedTarget > 0)
            {
                GroundStorageProperties own = LayProps(src.Itemstack);
                if (own == null || own.Layout != EnumGroundStorageLayout.Quadrants)
                {
                    outcome[0] = CodeOf(src) + " does not go into a quarter of the pile at " + P(p);
                    outcome[2] = "skip";
                    yield break;
                }
            }
            GroundStorageProperties props = topUp ? gs.StorageProps : LayProps(src.Itemstack);
            // A small lantern also lies on the ground (GroundStorable), but a plan naming the lantern block hangs it.
            int hangHow;
            bool hangs = kind.Block != null && HangVariant(kind.Block, out hangHow) != null;
            bool lay = topUp || (layArg ?? (props != null && !hangs));
            Block setBlock = null;
            List<BlockPos> multi = new List<BlockPos>();          // the other cells it takes (a trunk's second)
            if (!lay)
            {
                setBlock = kind.Block ?? src.Itemstack.Block;
                if (setBlock == null)
                {
                    if (props == null)
                    {
                        outcome[0] = CodeOf(src) + " is not a block and does not lie on the ground";
                        outcome[2] = "skip";
                        yield break;
                    }
                    lay = true;
                }
                else
                {
                    string bad = NotForPlans(setBlock);
                    if (bad != null)
                    {
                        outcome[0] = bad;
                        outcome[2] = "skip";
                        yield break;
                    }
                    int how;
                    if (HangVariant(setBlock, out how) != null)
                    {
                        // The torch in the hand as it is (an unlit one set unlit and lit then), turned by the wall it hangs on;
                        // a torch holder as held (empty: filled below if there is a lit torch for it).
                        string want, have;
                        Block held = src.Itemstack.Block;
                        if ((setBlock is BlockTorch && held is BlockTorch || setBlock is BlockTorchHolder && held is BlockTorchHolder)
                            && held.Variant.TryGetValue("state", out have) && setBlock.Variant.TryGetValue("state", out want) && have != want)
                        {
                            Block asHeld = sapi.World.GetBlock(setBlock.CodeWithVariant("state", have));
                            if (asHeld != null && asHeld.Id != 0) setBlock = asHeld;
                        }
                        Block side = HangSide(setBlock, p, open);
                        if (side == null)
                        {
                            outcome[0] = "nothing for " + kind.Name + " at " + P(p) + " to hang on or stand on yet";
                            yield break;
                        }
                        setBlock = side;
                    }
                    // A trunk's other cell: free as a player's placing wants it (Multiblock.CanPlaceBlock), and nobody's
                    // ground (19.10 e366: Михаил's four trunk-east «take more than one cell: that one goes up by hand», the
                    // store of Смоляной Бор full, and nobody to set them).
                    multi = MultiCells(setBlock, p);
                    foreach (BlockPos c in multi)
                    {
                        string mw = WorkBlocked(c, forPlayer);
                        Block there = ba.GetBlock(c, BlockLayersAccess.Solid);
                        if (mw != null || (there.Id != 0 && !there.IsReplacableBy(setBlock)))
                        {
                            outcome[0] = setBlock.Code.ToShortString() + " at " + P(p) + " takes " + P(c) + " too: "
                                + (mw != null ? mw.Replace("may not dig", "may not build") : there.Code.ToShortString() + " is there");
                            outcome[2] = "skip";
                            yield break;
                        }
                    }
                }
            }
            if (lay && (props == null || props.Layout == EnumGroundStorageLayout.WallHalves))
            {
                outcome[0] = CodeOf(src) + (props == null ? " cannot be laid on the ground" : " goes against a wall (stash)");
                outcome[2] = "skip";
                yield break;
            }
            // Something to put it on or against, as a player needs a face to click.
            if (!lay)
            {
                bool against = false;
                foreach (BlockFacing f in BlockFacing.ALLFACES)
                {
                    Block nb = ba.GetBlock(p.AddCopy(f), BlockLayersAccess.Solid);
                    if (nb.Id != 0 && nb.Replaceable < 6000) against = true;
                }
                if (!against)
                {
                    outcome[0] = "nothing to set " + P(p) + " against yet";
                    yield break;
                }
                // What falls without a firm top under it (a storage vessel: not on air, not on another vessel).
                if (setBlock.HasBehavior("UnstableFalling", sapi.ClassRegistry))
                {
                    BlockPos below = p.DownCopy();
                    if (!ba.GetBlock(below).CanAttachBlockAt(ba, setBlock, below, BlockFacing.UP))
                    {
                        outcome[0] = "nothing firm under " + P(p) + " for " + setBlock.Code.ToShortString() + " to stand on";
                        yield break;
                    }
                }
            }
            else if (!topUp)
            {
                BlockPos below = p.DownCopy();
                if (!ba.GetBlock(below).CanAttachBlockAt(ba, GroundStorageBlock, below, BlockFacing.UP))
                {
                    outcome[0] = "nothing firm under " + P(p) + " to lay things on";
                    yield break;
                }
            }
            // Within reach, and out of the way.
            string fail = null;
            IEnumerator<object> walk = ReachToPlace(p).GetEnumerator();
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
            }
            if (BodyIn(bot, p))
            {
                foreach (object s in MoveOutOf(p, open)) yield return s;
            }
            foreach (BlockPos c in multi)
            {
                if (BodyIn(bot, c)) foreach (object s in MoveOutOf(c, open)) yield return s;
            }
            if (AnyoneIn(p) || multi.Exists(c => AnyoneIn(c)))
            {
                outcome[0] = "someone stands at " + P(AnyoneIn(p) ? p : multi.Find(c => AnyoneIn(c)));
                yield break;
            }
            var centre = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
            // A cell up high (a roof, a gable) is set from the ground below it: a place within reach of it (Housing.cs).
            if (EyeAt(bot.ServerPos.XYZ).DistanceTo(centre) > PlaceReach)
            {
                foreach (object s in StandWithin(p, open)) yield return s;
            }
            if (EyeAt(bot.ServerPos.XYZ).DistanceTo(centre) > PlaceReach)
            {
                outcome[0] = fail ?? "cannot get within reach of " + P(p);
                yield break;
            }
            FaceTowards(centre);
            if (!lay)
            {
                PlayAnim("interactstatic");
                yield return 0.35;
                StopAnim("interactstatic");
                src = bot.RightHandItemSlot;
                if (src.Empty || !kind.Match(src.Itemstack))
                {
                    outcome[0] = "what I held is gone";
                    yield break;
                }
                if (AnyoneIn(p) || multi.Exists(c => AnyoneIn(c)))
                {
                    outcome[0] = "someone stepped into " + P(AnyoneIn(p) ? p : multi.Find(c => AnyoneIn(c)));
                    yield break;
                }
                Block now = ba.GetBlock(p, BlockLayersAccess.Solid);
                if (now.Id != 0 && !now.IsReplacableBy(setBlock))
                {
                    outcome[0] = P(p) + " got taken by " + now.Code.ToShortString();
                    yield break;
                }
                BlockPos gone = multi.Find(c => { Block b2 = ba.GetBlock(c, BlockLayersAccess.Solid); return b2.Id != 0 && !b2.IsReplacableBy(setBlock); });
                if (gone != null)
                {
                    outcome[0] = P(gone) + " got taken by " + ba.GetBlock(gone, BlockLayersAccess.Solid).Code.ToShortString();
                    yield break;
                }
                ItemStack one = src.TakeOut(1);
                src.MarkDirty();
                ba.SetBlock(setBlock.BlockId, p, one);              // as the game sets a placed block: with the stack's data
                if (ba.GetBlock(p, BlockLayersAccess.Solid).Id != setBlock.BlockId)
                {
                    ItemStack back = PutInBag(one);
                    if (back != null) sapi.World.SpawnItemEntity(back, bot.ServerPos.XYZ.Add(0, 0.5, 0));
                    outcome[0] = "the game would not keep " + setBlock.Code.ToShortString() + " at " + P(p);
                    yield break;
                }
                if (multi.Count > 0)
                {
                    // Its other cells the game fills with its multiblock parts (Multiblock.OnBlockPlaced, called by SetBlock);
                    // the model turned as a player in front of it turns it (BlockGenericTypedContainer.DoPlaceBlock).
                    var typed = ba.GetBlockEntity(p) as BlockEntityGenericTypedContainer;
                    string side;
                    if (typed != null && setBlock.Variant != null && setBlock.Variant.TryGetValue("side", out side))
                    {
                        typed.MeshAngle = SideMeshAngle(side);
                        typed.MarkDirty(true);
                    }
                    BlockPos bare = multi.Find(c => !ba.GetBlock(c, BlockLayersAccess.Solid).Code.Path.StartsWith("multiblock"));
                    if (bare != null) outcome[0] = setBlock.Code.ToShortString() + " set at " + P(p) + ", but its part at " + P(bare) + " is "
                        + ba.GetBlock(bare, BlockLayersAccess.Solid).Code.ToShortString();
                }
                // BlockIngotMold.DoPlaceBlock stores the consumed mold stack.
                // SetBlock alone leaves MoldLeft null, so the visible mold
                // refuses every pour. Preserve the actual item's data.
                var ingotMold = ba.GetBlockEntity(p) as BlockEntityIngotMold;
                if (ingotMold != null && setBlock is BlockIngotMold)
                {
                    ingotMold.MoldLeft = one.Clone();
                    ingotMold.MoldLeft.StackSize = 1;
                    ingotMold.QuantityMolds = 1;
                    ingotMold.MarkDirty(true);
                }
                // A lantern keeps its metal, lining and glass as the game's BlockLantern.DoPlaceBlock gives them (SetBlock alone
                // leaves the entity's defaults: a copper lantern whatever was crafted), and turns on the floor to the one setting it.
                var lantern = ba.GetBlockEntity(p) as BELantern;
                if (lantern != null && one != null && one.Attributes != null)
                {
                    string metal = one.Attributes.GetString("material"), lining = one.Attributes.GetString("lining"), glass = one.Attributes.GetString("glass");
                    if (metal != null) lantern.DidPlace(metal, lining ?? "plain", glass);
                    double ldx = bot.ServerPos.X - (p.X + 0.5), ldz = bot.ServerPos.Z - (p.Z + 0.5);
                    float eighth = (float)Math.PI / 8f;
                    lantern.MeshAngle = (float)Math.Round(Math.Atan2(ldx, ldz) / eighth) * eighth;
                    lantern.MarkDirty(true);
                }
                // A torch holder planned filled, set empty: a lit torch from the bag put in, as a player does
                // (BlockTorchHolder.OnBlockInteractStart takes only torch-basic-lit-up); not the one in the left hand.
                string holderWant;
                if (setBlock is BlockTorchHolder && ((BlockTorchHolder)setBlock).Empty && kind.Block is BlockTorchHolder
                    && kind.Block.Variant.TryGetValue("state", out holderWant) && holderWant == "filled")
                {
                    int ti = BagFind(st => st != null && st.Collectible.Code.Path == "torch-basic-lit-up");
                    Block filled = sapi.World.GetBlock(setBlock.CodeWithVariant("state", "filled"));
                    if (ti >= 0 && filled != null && filled.Id != 0)
                    {
                        ItemSlot ts = bag[ti];
                        int torchesBefore = CountCarried(st => st != null && st.Collectible.Code.Path == "torch-basic-lit-up");
                        ts.TakeOut(1);
                        ts.MarkDirty();
                        ba.ExchangeBlock(filled.BlockId, p);
                        setBlock = filled;
                        Progress("put a lit torch into the torch holder at " + P(p) + " (torches " + torchesBefore + " → "
                            + CountCarried(st => st != null && st.Collectible.Code.Path == "torch-basic-lit-up") + ")");
                    }
                    else outcome[0] = "the torch holder at " + P(p) + " is set empty: no lit torch in my bag to put in it";
                }
                ba.TriggerNeighbourBlockUpdate(p);
                // A fence joins its neighbours by its own code (n, ns, nesw...): the game reckons it when a neighbour
                // changes, so the piece just set is reckoned too, not left as the plan wrote it.
                if (setBlock is BlockFence) setBlock.OnNeighbourBlockChange(sapi.World, p, p);
                if (setBlock.Sounds != null && setBlock.Sounds.Place.Location != null) sapi.World.PlaySoundAt(setBlock.Sounds.Place, p, 0, null);
                // An unlit torch where a lit one is planned: lit now, as a player lights the torch he just hung.
                string plannedState;
                if (setBlock is BlockTorch && ((BlockTorch)setBlock).IsExtinct && kind.Block != null && kind.Block.Variant != null
                    && kind.Block.Variant.TryGetValue("state", out plannedState) && plannedState == "lit")
                {
                    var unlit = new string[1];
                    foreach (object s in LightSetTorch(p, unlit)) yield return s;
                    if (unlit[0] != null) outcome[0] = unlit[0];
                }
                SyncGear();
                SaveBag();
                outcome[2] = "placed";
                yield break;
            }
            // Laying down, as Shift + right click: a handful at a time (with Ctrl as much as the game allows).
            int target = mixedTarget > 0 ? mixedTarget : LayTarget(props, nArg);
            if (gs == null)
            {
                ba.SetBlock(GroundStorageBlock.BlockId, p);
                gs = ba.GetBlockEntity(p) as BlockEntityGroundStorage;
                if (gs == null)
                {
                    outcome[0] = "could not lay anything at " + P(p);
                    outcome[2] = "skip";
                    yield break;
                }
                double dx = bot.ServerPos.X - (p.X + 0.5), dz = bot.ServerPos.Z - (p.Z + 0.5);
                float quarter = (float)Math.PI / 2f;
                gs.MeshAngle = (float)Math.Round(Math.Atan2(dx, dz) / quarter) * quarter;
                gs.AttachFace = null;
                gs.DetermineStorageProperties(src);
                if (gs.StorageProps == null)
                {
                    ba.SetBlock(0, p);
                    outcome[0] = CodeOf(src) + " cannot be laid on the ground";
                    outcome[2] = "skip";
                    yield break;
                }
            }
            bool ranOut = false;
            for (int guard = 0; guard < 64 && gs.TotalStackSize < target; guard++)
            {
                src = bot.RightHandItemSlot;
                if ((src.Empty || !kind.Match(src.Itemstack)) && !Equip(kind.Match)) { ranOut = true; break; }     // more from the bag
                src = bot.RightHandItemSlot;
                ItemSlot into = null;
                // Messy12 (rot) is one stack of up to 12 in the first slot, as the game's putOrGetItemStacking lays it (27.10
                // eng-hozyain stand: 30 rot went 4 a cell — one in each of the four slots — and 6 stayed in the bag).
                bool oneStack = gs.StorageProps.Layout == EnumGroundStorageLayout.Stacking || gs.StorageProps.Layout == EnumGroundStorageLayout.Messy12;
                if (oneStack) into = gs.Inventory[0];
                else
                {
                    int cap = Math.Min(gs.Inventory.Count, LayCapacity(gs.StorageProps));
                    for (int k = 0; k < cap && into == null; k++) if (gs.Inventory[k].Empty) into = gs.Inventory[k];
                }
                if (into == null) break;
                int per = oneStack ? Math.Max(1, gs.BulkTransferQuantity) : 1;
                PlayAnim("interactstatic");
                yield return 0.25;
                StopAnim("interactstatic");
                if (AnyoneIn(p))
                {
                    outcome[0] = "someone stepped into " + P(p);
                    break;
                }
                string movedCode = CodeOf(src);
                int moved = src.TryPutInto(sapi.World, into, Math.Min(per, target - gs.TotalStackSize));
                if (moved <= 0) break;
                string cellKey = p.X + " " + p.Y + " " + p.Z;
                KeyValuePair<string, int> before;
                layLaid[cellKey] = new KeyValuePair<string, int>(movedCode,
                    moved + (layLaid.TryGetValue(cellKey, out before) && before.Key == movedCode ? before.Value : 0));
                src.MarkDirty();
                into.MarkDirty();
                gs.DetermineStorageProperties(null);                     // the stack's height for walking on it
                gs.MarkDirty(true);
                ba.TriggerNeighbourBlockUpdate(p);
                WallSound(gs);
                SyncGear();
            }
            SaveBag();
            if (gs.Inventory.Empty)
            {
                ba.SetBlock(0, p);
                outcome[0] = "nothing went down at " + P(p);
                yield break;
            }
            outcome[2] = "placed";
            if (gs.TotalStackSize < target && ranOut)
            {
                // Short for want of it, the pile is not done (18.10 e258 Твердислав: «placed 2 of 81, 79 were there
                // already (only 2 of 32 at …: I ran out)» with 24 logs in the bag — the pile takes firewood, and the hut
                // was counted built; neither he nor the routine could tell what to bring). What it ran out of, by its
                // name, and the cell counts as left: the same order with more of it lays the rest on.
                outcome[0] = "only " + gs.TotalStackSize + " of " + target + " at " + P(p) + ": I ran out of " + kind.Name.TrimStart('=');
                outcome[2] = "short";
            }
            else if (gs.TotalStackSize < target) outcome[0] = "only " + gs.TotalStackSize + " of " + target + " at " + P(p);
        }
    }
}
