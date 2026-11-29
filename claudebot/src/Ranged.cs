using System;
using System.Collections.Generic;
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
    /// shoot: a bow, a sling, a thrown spear, as a player uses them (22.10: «обучить НПС стрелять из лука, метать
    /// копьё, а также использовать пращу»). The weapon in the right hand, the ammunition in the bag (arrows for a bow, stones
    /// for a sling; a spear is thrown itself), drawn or swung as long as a player holds the right button, loosed along the
    /// look with the game's own spread (BaseAimingAccuracy: the longer the draw, the truer, up to 1 − 0.075/rangedWeaponsAcc;
    /// a random pitch and yaw drawn at each aim). The projectile is the game's own entity (EntityProjectile, EntityThrownStone)
    /// with the damage, tier and break chance ItemBow / ItemSling / ItemSpear give it: it flies by the game's physics and
    /// strikes by the game's code — the bot only aims, as a player's eye and hand do: up over the drop on the way and ahead
    /// of an animal on the run. The game's code of the items cannot be called for a bot (it takes the holder for a player:
    /// ItemSpear asks the player's entity, the bow's ammunition is looked for in a player's inventory), so it is followed here.
    ///   shoot [with=bow|sling|spear] (animal=&lt;id&gt; | what=&lt;kind&gt; | x= y= z=) [n=] [r=32] [for=]
    ///   retrieve [r=32] [all=true]    — arrows, stones and spears it loosed, lying about, picked up as a player walks to them
    /// Never at a player or a bot; a kept animal (born in a pen, let out of a trap, in someone's claim) only named by its
    /// number (animal=, as hunt). The bot sees its mark as a player: no shot through what hides it (Eyes.cs EntitySeen), none
    /// whose way a block stands in, none with a player, a bot or a kept animal in the line or where a miss would land.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>How far each is loosed at (m): beyond, the spread at full draw is wider than the game it is for.</summary>
        static double RangeOf(string kind) => kind == "bow" ? 32 : kind == "sling" ? 26 : 18;

        static string RangedKind(ItemStack st)
        {
            if (st == null || st.Collectible == null) return null;
            if (st.Collectible is ItemBow) return "bow";
            if (st.Collectible is ItemSling) return "sling";
            if (st.Collectible is ItemSpear && st.Collectible.Attributes?["spearEntityCode"].AsString(null) != null) return "spear";
            return null;
        }

        static bool IsAmmoFor(string kind, ItemStack st)
        {
            if (st == null || st.Collectible == null) return false;
            if (kind == "bow") return st.Collectible.Code.Path.StartsWith("arrow-");
            if (kind == "sling") return st.Collectible is ItemStone;
            return RangedKind(st) == "spear";
        }

        static string AmmoName(string kind) => kind == "bow" ? "arrows" : kind == "sling" ? "stones" : "spears";

        int AmmoCount(string kind) => CountCarried(st => IsAmmoFor(kind, st));

        bool HasWeapon(string kind) => RangedKind(bot.RightHandItemSlot?.Itemstack) == kind || BagFind(st => RangedKind(st) == kind) >= 0;

        /// <summary>The ranged weapon the bot can use now (with=… the one asked for): bow with arrows, sling with stones, a
        /// spear; null when it has none ready.</summary>
        string RangedReady(string want)
        {
            foreach (string k in new[] { "bow", "sling", "spear" })
            {
                if (want != null && want != k) continue;
                if (HasWeapon(k) && AmmoCount(k) > 0) return k;
            }
            return null;
        }

        /// <summary>Why the weapon asked for is not ready (no weapon, no ammunition).</summary>
        string RangedLack(string want)
        {
            if (want == null) return "I have no ranged weapon ready: a bow with arrows, a sling with stones (stone-*), or a spear";
            if (want != "bow" && want != "sling" && want != "spear") return "with= is bow, sling or spear (hand for none)";
            if (!HasWeapon(want)) return "I have no " + want + (want == "spear" ? " (spear-*; not the hacking one)" : "");
            return "I have no " + AmmoName(want) + " for my " + want + (want == "bow" ? " (arrow-*)" : want == "sling" ? " (stone-*)" : "");
        }

        bool EquipRanged(string kind) => Equip(st => RangedKind(st) == kind);

        /// <summary>The projectile entity the weapon looses with the ammunition carried (the item's own choice: the arrow's
        /// arrowEntityCode or arrow-{material}, thrownstone-{rock}, the spear's spearEntityCode); null with none.</summary>
        string ProjectileCodeFor(string kind)
        {
            ItemStack weapon = RangedKind(bot.RightHandItemSlot?.Itemstack) == kind ? bot.RightHandItemSlot.Itemstack : null;
            if (weapon == null)
            {
                int w = BagFind(st => RangedKind(st) == kind);
                if (w < 0) return null;
                weapon = bag[w].Itemstack;
            }
            ItemStack ammo = kind == "spear" ? weapon : null;
            if (ammo == null)
            {
                int a = BagFind(st => IsAmmoFor(kind, st));
                if (a < 0) return null;
                ammo = bag[a].Itemstack;
            }
            return kind == "bow" ? ammo.ItemAttributes?["arrowEntityCode"].AsString(null) ?? "arrow-" + ammo.Collectible.Variant["material"]
                : kind == "sling" ? "thrownstone-" + ammo.Collectible.Variant["rock"]
                : weapon.Collectible.Attributes?["spearEntityCode"].AsString(null);
        }

        // ---- the flight ----

        /// <summary>
        /// The physics a projectile flies by (EntityBehaviorPassivePhysics): its air drag per 1/33 s, gravity in blocks per
        /// tick per second, and the launch speed in blocks per tick (1/60 s) the item gives it. Read from the live projectile
        /// after the first shot of a kind (the json puts the factors in different places for different projectiles).
        /// </summary>
        sealed class Ballistic
        {
            public double Drag, Grav, Speed;
        }

        static readonly Dictionary<string, double[]> flightOf = new Dictionary<string, double[]>();

        Ballistic BallisticOf(string kind, string entityCode)
        {
            double speed = (kind == "bow" ? 1.0 : kind == "sling" ? 0.8 : 0.65) * bot.Stats.GetBlended("bowDrawingStrength");
            double[] known;
            if (flightOf.TryGetValue(entityCode, out known)) return new Ballistic { Drag = known[0], Grav = known[1], Speed = speed };
            double airDrag = 1, grav = 1;
            EntityProperties type = sapi.World.GetEntityType(new AssetLocation(entityCode));
            JsonObject[] bh = type?.Server?.BehaviorsAsJsonObj;
            if (bh != null)
                foreach (JsonObject j in bh)
                    if (j["code"].AsString(null) == "passivephysics")
                    {
                        airDrag = j["airDragFactor"].AsDouble(j["airDragFallingFactor"].AsDouble(1));
                        grav = j["gravityFactor"].AsDouble(1);
                    }
            return new Ballistic { Drag = 1 - (1 - GlobalConstants.AirDragAlways) * airDrag, Grav = GlobalConstants.GravityPerSecond * grav, Speed = speed };
        }

        /// <summary>The flight as EntityBehaviorPassivePhysics steps it (small steps of the game's MotionAndCollision, in
        /// the air): visit(position, seconds) each step, until it returns false or maxT.</summary>
        static void Fly(Vec3d from, Vec3d dir, Ballistic b, double maxT, System.Func<Vec3d, double, bool> visit)
        {
            const double dt = 1 / 300.0;
            double drag = Math.Pow(b.Drag, dt * 33);
            double vx = dir.X * b.Speed, vy = dir.Y * b.Speed, vz = dir.Z * b.Speed;
            var p = new Vec3d(from.X, from.Y, from.Z);
            for (double t = dt; t <= maxT; t += dt)
            {
                vx *= drag;
                vy *= drag;
                vz *= drag;
                vy -= b.Grav * dt;
                p.X += vx * 60 * dt;
                p.Y += vy * 60 * dt;
                p.Z += vz * 60 * dt;
                if (!visit(p, t)) return;
            }
        }

        static Vec3d Direction(double yaw, double pitch) => new Vec3d(Math.Sin(yaw) * Math.Cos(pitch), Math.Sin(pitch), Math.Cos(yaw) * Math.Cos(pitch));

        /// <summary>The pitch that brings the projectile to the mark (low arc), with the flight's seconds; NaN when the mark is
        /// beyond its reach.</summary>
        static double PitchFor(Vec3d from, Vec3d mark, Ballistic b, out double flight)
        {
            double dx = mark.X - from.X, dz = mark.Z - from.Z;
            double d = Math.Sqrt(dx * dx + dz * dz), dy = mark.Y - from.Y;
            double yaw = Math.Atan2(dx, dz);
            System.Func<double, double[]> heightAt = pitch =>
            {
                double y = double.NegativeInfinity, tt = 0;
                Fly(from, Direction(yaw, pitch), b, 4, (p, t) =>
                {
                    double h = Math.Sqrt(Sq(p.X - from.X) + Sq(p.Z - from.Z));
                    if (h < d && p.Y > from.Y - 40) return true;
                    if (h >= d) { y = p.Y - from.Y; tt = t; }
                    return false;
                });
                return new[] { y, tt };
            };
            double lo = -1.2, hi = 0.75;           // a low arc only: the top of the reach is at about 45°
            double[] top = heightAt(hi);
            flight = top[1];
            if (top[0] < dy) return double.NaN;
            for (int i = 0; i < 32; i++)
            {
                double mid = (lo + hi) / 2;
                double[] r = heightAt(mid);
                if (r[0] < dy) lo = mid;
                else
                {
                    hi = mid;
                    flight = r[1];
                }
            }
            return hi;
        }

        /// <summary>Where the projectile starts: before the eyes, a little to the side its hand holds it (the items' offsets).</summary>
        Vec3d LaunchFrom(string kind, double yaw)
        {
            Vec3d eye = EyeAt(bot.ServerPos.XYZ);
            double fwd = kind == "sling" ? 0.4 : 0.3, up = kind == "sling" ? -0.2 : 0;
            return eye.Add(Math.Sin(yaw) * fwd, up, Math.Cos(yaw) * fwd);
        }

        /// <summary>A creature's middle, aimed at.</summary>
        static Vec3d MarkOf(Entity e)
        {
            double h = e.SelectionBox != null ? Math.Max(0.2, e.SelectionBox.Y2) : 0.6;
            return e.ServerPos.XYZ.AddCopy(0, h * 0.5, 0);
        }

        bool KeptAnimal(Entity e) => IsAnimal(e) && (e.Attributes.GetString("origin", null) == "playerplaced"
            || KeptBorn(e) || WorkBlocked(e.ServerPos.AsBlockPos, null) != null);

        /// <summary>One that must not be struck by a stray shot: a player, a bot, a kept animal (not the one aimed at).</summary>
        bool NotToStrike(Entity e, Entity target) => e != null && e != bot && e != target && e.Alive
            && (e is EntityPlayer || e is EntityPlayerBot || KeptAnimal(e));

        sealed class ShotAim
        {
            public double Yaw, Pitch, Flight, Dist;
            public Vec3d From, Mark, Lands;
            public string WhyNot;
        }

        /// <summary>
        /// The aim at a mark from where the bot stands (no spread): the pitch over the drop, and the way checked as a player's
        /// eye checks it before loosing — the mark in sight, no block on the way, no one not to strike in the line or where
        /// the projectile would land past a miss.
        /// </summary>
        ShotAim AimAt(string kind, Ballistic b, Entity target, Vec3d point, Vec3d lead)
        {
            Vec3d mark = target != null ? MarkOf(target).Add(lead) : point;
            var a = new ShotAim { Mark = mark };
            double dx = mark.X - bot.ServerPos.X, dz = mark.Z - bot.ServerPos.Z;
            a.Yaw = Math.Atan2(dx, dz);
            a.From = LaunchFrom(kind, a.Yaw);
            a.Dist = a.From.DistanceTo(mark);
            if (a.Dist > RangeOf(kind))
            {
                a.WhyNot = "too far for a " + kind + ": " + (int)a.Dist + " m (up to " + (int)RangeOf(kind) + ")";
                return a;
            }
            Vec3d eye = EyeAt(bot.ServerPos.XYZ);
            int rays = 0;
            if (target != null ? !EntitySeen(eye, target, ref rays) : !SightClear(eye, mark))
            {
                a.WhyNot = "I do not see " + (target != null ? target.Code.Path : "the mark at " + P(mark)) + " from here";
                return a;
            }
            double flight;
            a.Pitch = PitchFor(a.From, mark, b, out flight);
            a.Flight = flight;
            if (double.IsNaN(a.Pitch))
            {
                a.WhyNot = "out of a " + kind + "'s reach: it falls short of " + P(mark);
                return a;
            }
            // The way: block by block, then on past the mark to where a miss comes down.
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var cell = new BlockPos(0, 0, 0, 0);
            double markH = Math.Sqrt(Sq(mark.X - a.From.X) + Sq(mark.Z - a.From.Z));
            string why = null;
            Vec3d last = null;
            double nextPeople = 0;
            Fly(a.From, Direction(a.Yaw, a.Pitch), b, 4, (p, t) =>
            {
                double h = Math.Sqrt(Sq(p.X - a.From.X) + Sq(p.Z - a.From.Z));
                cell.Set((int)Math.Floor(p.X), (int)Math.Floor(p.Y), (int)Math.Floor(p.Z));
                Block bl = ba.GetBlock(cell);
                Cuboidf[] boxes = bl.Id == 0 ? null : bl.GetCollisionBoxes(ba, cell);
                bool inBlock = false;
                if (boxes != null)
                    foreach (Cuboidf c in boxes)
                        if (c != null && p.X - cell.X >= c.X1 && p.X - cell.X <= c.X2 && p.Y - cell.Y >= c.Y1 && p.Y - cell.Y <= c.Y2
                            && p.Z - cell.Z >= c.Z1 && p.Z - cell.Z <= c.Z2) inBlock = true;
                if (inBlock)
                {
                    bool markCell = cell.X == (int)Math.Floor(mark.X) && cell.Y == (int)Math.Floor(mark.Y) && cell.Z == (int)Math.Floor(mark.Z);
                    if (h < markH - 0.4 && !markCell) why = bl.Code.Path + " at " + P(cell) + " is in the way";
                    last = p.Clone();
                    return false;
                }
                if (t >= nextPeople)
                {
                    nextPeople = t + 0.02;
                    // Before the mark any creature standing in the line (a wild one too: 22.10 sandbox, the arrow for a hare
                    // struck the ram between); past it, where a miss flies on, only those never to be struck.
                    bool before = h < markH - 0.5;
                    Entity e = sapi.World.GetNearestEntity(p, 3, 3, en => (before ? en != bot && en != target && en.Alive && en is EntityAgent
                            : NotToStrike(en, target))
                        && en.SelectionBox != null && en.SelectionBox.ToDouble().Translate(en.ServerPos.X, en.ServerPos.Y, en.ServerPos.Z).ShortestDistanceFrom(p.X, p.Y, p.Z) < (before ? 0.6 : 1.2));
                    if (e != null)
                    {
                        why = (e is EntityPlayer ep ? "the player " + ep.Player?.PlayerName : e is EntityPlayerBot ? "a bot"
                                : (KeptAnimal(e) ? "a kept " : "") + e.Code.Path + " #" + e.EntityId)
                            + " is " + (before ? "in the line" : "past the mark, where a miss would fly") + " at " + P(e.ServerPos.XYZ);
                        return false;
                    }
                }
                last = p.Clone();
                return p.Y > mark.Y - 30;
            });
            a.Lands = last;
            a.WhyNot = why;
            return a;
        }

        // ---- loosing ----

        /// <summary>What one shot did.</summary>
        sealed class Shot
        {
            public string Kind, Ammo;
            public bool Loosed, Hit, Killed, Broke, OtherHit;
            public double Dist, Off;
            public Entity Proj;
            public Vec3d Landed;
            public string Note, Struck;
        }

        sealed class ShotTally
        {
            public readonly List<Shot> Shots = new List<Shot>();
            public int Picked, Lost;
            public readonly List<string> NotPicked = new List<string>();
            public int Loosed => Shots.FindAll(s => s.Loosed).Count;
            public int Hits => Shots.FindAll(s => s.Hit).Count;
        }

        // Projectiles in the air with no player about: their physics stepped here, as BotPhysics steps the bot's (the server
        // moves an entity only while a player tracks it; with nobody near an arrow would hang where it left the bow).
        readonly List<Entity> inFlight = new List<Entity>();
        long flightTicker;
        float flightAccum;

        void StepFlights(float dt)
        {
            const float step = 1f / 30f;
            flightAccum = Math.Min(flightAccum + dt, 0.5f);
            while (flightAccum >= step)
            {
                flightAccum -= step;
                foreach (Entity e in inFlight.ToArray())
                {
                    var pp = e.GetBehavior<EntityBehaviorPassivePhysics>();
                    if (!e.Alive || pp == null || sapi.World.ElapsedMilliseconds - e.Attributes.GetLong("claudebotLoosed", 0) > 12000)
                    {
                        e.AlwaysActive = false;
                        inFlight.Remove(e);
                        continue;
                    }
                    if (e.IsTracked != 0) continue;
                    pp.OnPhysicsTick(step);
                    pp.AfterPhysicsTick(step);
                }
            }
            if (inFlight.Count == 0 && flightTicker != 0)
            {
                sapi.Event.UnregisterGameTickListener(flightTicker);
                flightTicker = 0;
            }
        }

        void Watch(Entity proj)
        {
            proj.AlwaysActive = true;           // ticking with no player near, as the bot's own body
            proj.State = EnumEntityState.Active;
            proj.Attributes.SetLong("claudebotLoosed", sapi.World.ElapsedMilliseconds);
            inFlight.Add(proj);
            if (flightTicker == 0) flightTicker = sapi.Event.RegisterGameTickListener(StepFlights, 1);
        }

        /// <summary>The aim at a creature from where the bot stands now, with the ammunition it would loose.</summary>
        ShotAim AimNow(string kind, Entity target)
        {
            string code = ProjectileCodeFor(kind);
            if (code == null) return new ShotAim { WhyNot = RangedLack(kind) };
            return AimAt(kind, BallisticOf(kind, code), target, null, new Vec3d());
        }

        /// <summary>The distance from a point to the segment a–b.</summary>
        static double SegmentDist(Vec3d a, Vec3d b, Vec3d p)
        {
            double dx = b.X - a.X, dy = b.Y - a.Y, dz = b.Z - a.Z;
            double len = dx * dx + dy * dy + dz * dz;
            double k = len < 1e-9 ? 0 : GameMath.Clamp(((p.X - a.X) * dx + (p.Y - a.Y) * dy + (p.Z - a.Z) * dz) / len, 0, 1);
            return Math.Sqrt(Sq(a.X + dx * k - p.X) + Sq(a.Y + dy * k - p.Y) + Sq(a.Z + dz * k - p.Z));
        }

        static float HealthOf(Entity e) => e?.GetBehavior<EntityBehaviorHealth>()?.Health ?? 0;

        /// <summary>
        /// One shot (throw) at a creature or a point: the weapon into the hand, drawn as long as a player holds it, the aim
        /// taken again at the release (ahead of the creature as it moves), the projectile loosed and watched till it lies
        /// still or is gone. No ammunition spent when the way closes during the draw.
        /// </summary>
        IEnumerable<object> Loose(string kind, Entity target, Vec3d point, Shot shot, Fight backing = null)
        {
            shot.Kind = kind;
            if (!EquipRanged(kind)) throw new TaskFail(RangedLack(kind));
            ItemSlot hand = bot.RightHandItemSlot;
            ItemStack weapon = hand.Itemstack;
            string entityCode = ProjectileCodeFor(kind);
            if (entityCode == null) throw new TaskFail(RangedLack(kind));
            EntityProperties type = sapi.World.GetEntityType(new AssetLocation(entityCode));
            if (type == null) throw new TaskFail("the game has no projectile " + entityCode + " for my " + kind);
            Ballistic b = BallisticOf(kind, entityCode);
            ShotAim aim = AimAt(kind, b, target, point, new Vec3d());
            shot.Dist = aim.Dist;
            if (aim.WhyNot != null)
            {
                shot.Note = aim.WhyNot;
                yield break;
            }
            // The draw: the aim animation, the item's look of a drawn bow, as long as a player holds the button.
            string aimAnim = kind == "bow" ? weapon.Collectible.Attributes?["aimAnimation"].AsString(null) ?? "bowaim" : kind == "sling" ? "slingaimbalearic" : "throwaim";      // (the shape's name: the player's code "aim" plays it)
            string loosedAnim = kind == "bow" ? "bowhit" : kind == "sling" ? "slingthrowbalearic" : "throw";
            double hold = kind == "bow" ? 1.1 : kind == "sling" ? 1.2 : 0.9;      // the game's least: 0.65, 0.75, 0.35
            FaceTowards(aim.Mark);
            PlayAnim(aimAnim);
            sapi.World.PlaySoundAt(new AssetLocation("sounds/bow-draw"), bot, null, false, 8, 1);
            if (kind != "spear")
            {
                weapon.Attributes.SetInt("renderVariant", 3);
                hand.MarkDirty();
                SyncGear();
            }
            double randPitch = sapi.World.Rand.NextDouble() - 0.5, randYaw = sapi.World.Rand.NextDouble() - 0.5;      // EntityBehaviorAimingAccuracy
            double start = Seconds;
            Vec3d seen0 = target?.ServerPos.XYZ.Clone();
            double t0 = Seconds, t1 = t0;
            Vec3d seen1 = seen0;
            bool onTheBody = false;
            while (Seconds - start < hold)
            {
                if (backing != null)
                {
                    if (VolleyTooClose(backing)) { onTheBody = true; break; }
                    BackOff(backing, true);
                    yield return null;
                    // Led by how it runs now, not over the whole draw (one standing that set off: every throw fell behind).
                    if (Seconds - t1 >= 0.25 && target.Alive)
                    {
                        seen0 = seen1;
                        t0 = t1;
                        seen1 = target.ServerPos.XYZ.Clone();
                        t1 = Seconds;
                    }
                }
                else yield return 0.2;
                if (target != null && !target.Alive) break;
                if (target != null) FaceTowards(target.ServerPos.XYZ);
            }
            StopAnim(aimAnim);
            if (kind != "spear")
            {
                weapon.Attributes.SetInt("renderVariant", 0);
                hand.MarkDirty();
                SyncGear();
            }
            if (onTheBody)
            {
                shot.Note = "it came too close to loose the " + kind;
                yield break;
            }
            if (target != null && !target.Alive)
            {
                shot.Note = target.Code.Path + " is dead already";
                yield break;
            }
            // Ahead of a creature on the move, by how far it went during the draw.
            if (target != null)
            {
                double secs = Math.Max(0.2, Seconds - t0);
                Vec3d v = target.ServerPos.XYZ.SubCopy(seen0).Mul(1 / secs);
                v.Y = 0;
                if (v.Length() > 12) v = v.Normalize().Mul(12);
                aim = AimAt(kind, b, target, point, new Vec3d());
                for (int i = 0; i < 2 && aim.WhyNot == null; i++) aim = AimAt(kind, b, target, point, v.Clone().Mul(Math.Max(0, aim.Flight)));
            }
            else aim = AimAt(kind, b, null, point, new Vec3d());
            shot.Dist = aim.Dist;
            if (aim.WhyNot != null)
            {
                shot.Note = aim.WhyNot + " (I lowered the " + kind + " without loosing)";
                yield break;
            }
            // The spread of the game's BaseAimingAccuracy at this draw, as a player's (the bow's own accuracy bonus counted).
            float accStat = bot.Stats.GetBlended("rangedWeaponsAcc") + (weapon.Collectible.Attributes?["statModifier"]["rangedWeaponsAcc"].AsFloat(0) ?? 0);
            float speedStat = bot.Stats.GetBlended("rangedWeaponsSpeed") * (weapon.ItemAttributes?["rangedWeaponsSpeedMul"].AsFloat(1) ?? 1);
            float since = (float)(Seconds - start);
            float acc = GameMath.Clamp(since * speedStat * 1.7f, 0, Math.Min(1 - 0.075f / Math.Max(0.1f, accStat), 1));
            if (since >= 0.75f) acc += GameMath.Sin(since * 8) / 80f / Math.Max(1, accStat);
            double spread = Math.Max(0.001, 1 - acc) * 0.75;
            Vec3d dir = Direction(aim.Yaw + randYaw * spread, aim.Pitch + randPitch * spread);
            // The ammunition out of the bag (the spear out of the hand), the projectile as the item makes it.
            ItemStack loosed;
            if (kind == "spear") loosed = hand.TakeOut(1);
            else
            {
                int ammoAt = BagFind(st => IsAmmoFor(kind, st));
                if (ammoAt < 0) throw new TaskFail(RangedLack(kind));
                loosed = bag[ammoAt].TakeOut(1);
                bag[ammoAt].MarkDirty();
            }
            hand.MarkDirty();
            SaveBag();
            shot.Ammo = CodeOf(loosed);
            Entity proj = sapi.World.ClassRegistry.CreateEntity(type);
            var ip = proj as IProjectile;
            if (ip == null)
            {
                PutInBag(loosed);
                throw new TaskFail(entityCode + " is no projectile");
            }
            ip.FiredBy = bot;
            ip.ProjectileStack = loosed;
            ip.WeaponStack = weapon;
            if (kind == "bow")
            {
                ip.Damage = (weapon.Collectible.Attributes?["damage"].AsFloat(0) ?? 0) + (loosed.Collectible.Attributes?["damage"].AsFloat(0) ?? 0);
                ip.DamageTier = weapon.Collectible.Attributes?["damageTier"].AsInt(0) ?? 0;
                ip.DropOnImpactChance = 1 - (loosed.ItemAttributes?["breakChanceOnImpact"].AsFloat(0.5f) ?? 0.5f);
                ip.IgnoreInvFrames = weapon.Collectible.Attributes?["ignoreInvFrames"].AsBool(false) ?? false;
            }
            else if (kind == "sling")
            {
                ip.Damage = ((weapon.Collectible.Attributes?["damage"].AsFloat(0) ?? 0) + (loosed.Collectible.Attributes?["damage"].AsFloat(0) ?? 0))
                    * bot.Stats.GetBlended("rangedWeaponsDamage");
            }
            else
            {
                ip.Damage = weapon.Collectible.Attributes?["damage"].AsFloat(1.5f) ?? 1.5f;
                ip.DamageTier = weapon.Collectible.Attributes?["damageTier"].AsInt(0) ?? 0;
                ip.DropOnImpactChance = 1.1f;
                ip.DamageStackOnImpact = true;
                ip.Weight = 0.3f;
                ip.IgnoreInvFrames = weapon.Collectible.Attributes?["ignoreInvFrames"].AsBool(false) ?? false;
            }
            proj.Pos.SetPos(aim.From);
            proj.Pos.Motion.Set(dir.X * b.Speed, dir.Y * b.Speed, dir.Z * b.Speed);
            proj.World = sapi.World;
            ip.PreInitialize();
            float hp0 = HealthOf(target);
            sapi.World.SpawnPriorityEntity(proj);
            Watch(proj);
            var pp = proj.GetBehavior<EntityBehaviorPassivePhysics>();
            if (pp != null && !flightOf.ContainsKey(entityCode)) flightOf[entityCode] = new[] { pp.AirDragValue, pp.GravityPerSecond };
            sapi.World.PlaySoundAt(new AssetLocation(kind == "bow" ? "sounds/bow-release" : kind == "sling" ? "sounds/tool/sling1" : "sounds/player/throw"), bot, null, false, 8, kind == "sling" ? 0.25f : 1);
            if (kind != "spear") weapon.Collectible.DamageItem(sapi.World, bot, hand, 1);
            hand.MarkDirty();
            PlayAnim(loosedAnim);
            shot.Loosed = true;
            shot.Proj = proj;
            // A thrown spear: the next one into the hand, as the game refills a player's slot.
            if (kind == "spear" && hand.Empty) EquipRanged("spear");
            SyncGear();
            if (backing == null) yield return 0.4;
            else
                for (double until = Seconds + 0.4; Seconds < until;)
                {
                    BackOff(backing, false);
                    yield return null;
                }
            StopAnim(loosedAnim);
            // Watched till it lies still or is gone (broken, or a stone spent on the blow).
            // How near it came to the mark on the way (a stone bounces off a wall and rolls on: where it comes to rest says
            // little of the throw, 22.10 sandbox).
            Vec3d lastAt = proj.Pos.XYZ.Clone(), prevAt = aim.From.Clone();
            double nearest = double.MaxValue;
            double flyStart = Seconds, stillSince = 0;
            while (Seconds - flyStart < 8)
            {
                if (!proj.Alive) break;
                lastAt = proj.Pos.XYZ.Clone();
                // Only in flight: a beast running over the spear that lies there is no "0 m off".
                if (target == null || prevAt.DistanceTo(lastAt) > 0.15)
                    nearest = Math.Min(nearest, SegmentDist(prevAt, lastAt, target != null ? MarkOf(target) : point));
                prevAt = lastAt;
                if (proj.Pos.Motion.Length() < 0.005)
                {
                    if (stillSince == 0) stillSince = Seconds;
                    else if (Seconds - stillSince > 0.4) break;
                }
                else stillSince = 0;
                if (backing != null)
                {
                    // In a fight the arrow is not watched to where it rolls: over at the blow, or when past the mark.
                    if (!target.Alive || HealthOf(target) < hp0 - 0.001) break;
                    if (Seconds - flyStart > 1.2) break;
                    BackOff(backing, false);
                    yield return null;
                    continue;
                }
                if (target != null && (!target.Alive || HealthOf(target) < hp0 - 0.001) && Seconds - flyStart > 0.5) break;
                yield return 0.05;
            }
            shot.Landed = lastAt;
            shot.Broke = !proj.Alive;
            if (target != null)
            {
                shot.Hit = !target.Alive || HealthOf(target) < hp0 - 0.001;
                shot.Killed = !target.Alive;
                shot.OtherHit = !shot.Hit && ip.EntityHit;
                shot.Off = shot.Hit ? 0 : Math.Max(0, nearest - 0.3);
            }
            else
            {
                shot.Off = Math.Min(nearest, lastAt.DistanceTo(point));
                shot.Hit = shot.Off <= 0.7;
            }
            if (!shot.Hit && ip.EntityHit)
            {
                // What it struck instead, named as a player sees where the arrow went (22.10 sandbox: the carcasses of
                // game shot before, lying in the line, took three arrows).
                Entity other = sapi.World.GetNearestEntity(lastAt, 2, 2, en => en != bot && en != target && en != proj
                    && !(en is IProjectile) && !(en is EntityItem));
                shot.OtherHit = true;
                shot.Struck = other == null ? null : (other.Alive ? "" : "the carcass of ") + other.Code.Path + " #" + other.EntityId;
            }
            if (shot.Proj != null && shot.Proj.Alive) myShots.Add(shot.Proj.EntityId);
        }

        // The projectiles this bot loosed (entity ids): retrieve picks them up; the game keeps the shooter's id with each too.
        readonly List<long> myShots = new List<long>();

        bool MineToPick(Entity e, bool all) => e is IProjectile ip && e.Alive && ip.ProjectileStack != null
            && (all || myShots.Contains(e.EntityId) || (bot != null && e.WatchedAttributes.GetLong("firedBy", 0) == bot.EntityId)
                || NobodysShot(e));

        /// <summary>A projectile whose thrower is not about (gone, dead, never known): nobody's, picked up as a player would
        /// (23.10 «Рудный Ключ»: Ратмир's spear stood in the ground where the doe killed him).</summary>
        bool NobodysShot(Entity e)
        {
            long by = e.WatchedAttributes.GetLong("firedBy", 0);
            if (by == 0) return true;
            Entity who = sapi.World.GetEntityById(by);
            return who == null || !who.Alive;
        }

        /// <summary>Within a player's pick-up of where the bot stands (the game's collecting by the body).</summary>
        bool InPickReach(Entity e)
        {
            Vec3d c = bot.ServerPos.XYZ.AddCopy(0, 0.9, 0);
            return HorizDist(c, e.ServerPos.XYZ) <= 1.7 && e.ServerPos.Y - bot.ServerPos.Y > -1.2 && e.ServerPos.Y - bot.ServerPos.Y < 2.6;
        }

        /// <summary>
        /// The arrows, stones, spears lying about (the bot's own, all=true anyone's), walked to and picked up as a player
        /// collects them: once one lies still (CanCollect), its stack — OnCollected — into the bag, the projectile gone.
        /// One stuck high in a tree or a wall out of reach is named with its place.
        /// </summary>
        IEnumerable<object> PickShots(List<Entity> lying, ShotTally tally)
        {
            foreach (Entity e in lying)
            {
                if (!e.Alive) continue;
                var ip = e as IProjectile;
                string code = CodeOf(ip?.ProjectileStack) ?? e.Code.Path;
                if (!InPickReach(e))
                {
                    string fail = null;
                    IEnumerator<object> walk = WalkTo(e.ServerPos.XYZ, 1.0, 20).GetEnumerator();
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
                        if (!e.Alive || InPickReach(e)) break;
                    }
                    if (!e.Alive) continue;
                    if (!InPickReach(e))
                    {
                        tally.NotPicked.Add(code + " at " + P(e.ServerPos.XYZ) + (fail != null ? " (" + fail + ")" : e.ServerPos.Y - bot.ServerPos.Y > 2 ? " (stuck up out of my reach)" : " (out of my reach)"));
                        continue;
                    }
                }
                for (int i = 0; i < 20 && e.Alive && !e.CanCollect(bot); i++) yield return 0.1;
                if (!e.Alive) continue;
                FaceTowards(e.ServerPos.XYZ);
                ItemStack st = e.OnCollected(bot);
                if (st == null) continue;
                ItemStack rest = PutInBag(st.Clone());
                if (rest != null)
                {
                    tally.NotPicked.Add(code + " at " + P(e.ServerPos.XYZ) + " (my bag is full)");
                    continue;
                }
                e.Die(EnumDespawnReason.PickedUp);
                myShots.Remove(e.EntityId);
                tally.Picked++;
                Progress("picked up " + code);
                yield return 0.3;
            }
            // A spear back into the hand when it is the weapon (a bow or a sling stays where it is).
            ItemStack held = bot.RightHandItemSlot?.Itemstack;
            if (held == null && BagFind(st => RangedKind(st) == "spear") >= 0) EquipRanged("spear");
            SaveBag();
        }

        /// <summary>The projectiles of these shots still lying about (not broken, not picked up), the nearest first.</summary>
        List<Entity> LyingOf(ShotTally t)
        {
            var lying = new List<Entity>();
            foreach (Shot s in t.Shots)
                if (s.Proj != null && s.Proj.Alive && !lying.Contains(s.Proj) && s.Proj.ServerPos.DistanceTo(bot.ServerPos.XYZ) < 64) lying.Add(s.Proj);
            lying.Sort((a, c) => a.ServerPos.DistanceTo(bot.ServerPos.XYZ).CompareTo(c.ServerPos.DistanceTo(bot.ServerPos.XYZ)));
            return lying;
        }

        List<Entity> LyingShots(Vec3d around, double r, bool all)
        {
            var list = new List<Entity>(sapi.World.GetEntitiesAround(around, (float)r, (float)Math.Max(8, r / 2), e => MineToPick(e, all)));
            list.Sort((a, c) => a.ServerPos.DistanceTo(bot.ServerPos.XYZ).CompareTo(c.ServerPos.DistanceTo(bot.ServerPos.XYZ)));
            return list;
        }

        /// <summary>What the shots did, for the job's status: hits, misses with how far off, broken ones, picked up, left.</summary>
        string ShotsText(ShotTally t, string kind)
        {
            if (t.Shots.Count == 0) return "";
            var parts = new List<string>();
            int loosed = t.Loosed;
            if (loosed > 0)
            {
                var miss = new List<string>();
                int broke = 0, spent = 0;
                foreach (Shot s in t.Shots)
                {
                    if (!s.Loosed) continue;
                    if (!s.Hit) miss.Add(s.OtherHit ? "struck " + (s.Struck ?? "something else") : N(Math.Round(s.Off, 1)) + " m off");
                    if (s.Broke) { if (s.Hit && s.Kind == "sling") spent++; else broke++; }
                }
                parts.Add(loosed + " " + (kind == "spear" ? "throw" : "shot") + (loosed == 1 ? "" : "s") + " (" + (kind ?? "ranged") + ", "
                    + string.Join(", ", t.Shots.FindAll(s => s.Loosed).ConvertAll(s => (int)Math.Round(s.Dist) + " m").ToArray()) + "): "
                    + t.Hits + " hit" + (miss.Count > 0 ? ", " + miss.Count + " missed (" + string.Join(", ", miss.ToArray()) + ")" : "")
                    + (broke > 0 ? "; " + broke + " broke" : "") + (spent > 0 ? "; " + spent + " stone" + (spent == 1 ? "" : "s") + " shattered on the blow" : ""));
            }
            var notes = t.Shots.FindAll(s => !s.Loosed && s.Note != null).ConvertAll(s => s.Note);
            if (notes.Count > 0) parts.Add((loosed > 0 ? "stepped nearer when " : "not loosed: ") + string.Join("; ", Distinct(notes).ToArray()));
            if (t.Picked > 0) parts.Add("picked up " + t.Picked);
            if (t.NotPicked.Count > 0) parts.Add("left lying: " + string.Join("; ", t.NotPicked.ToArray()));
            if (kind != null) parts.Add(AmmoName(kind) + " left " + AmmoCount(kind) + (kind != "spear" && !HasWeapon(kind) ? " (my " + kind + " broke)" : ""));
            return string.Join("; ", parts.ToArray());
        }

        static List<string> Distinct(List<string> l)
        {
            var r = new List<string>();
            foreach (string s in l) if (!r.Contains(s)) r.Add(s);
            return r;
        }

        /// <summary>The target of shoot: a creature named (animal=), the nearest wild one of a kind in sight (what=), or a point.</summary>
        Entity ShootTarget(JObject o, double r, out Vec3d point)
        {
            point = null;
            long[] chosen = ChosenAnimals(o["animal"]);
            if (chosen != null)
            {
                Entity e = sapi.World.GetEntityById(chosen[0]);
                if (e == null || !e.Alive) throw new TaskFail("#" + chosen[0] + " is not here alive");
                if (!IsAnimal(e)) throw new TaskFail("#" + chosen[0] + " (" + e.Code.Path + ") is no animal: I shoot at game only, never at a player or a bot");
                string why = WorkBlocked(e.ServerPos.AsBlockPos, ForPlayer(o));
                if (why != null) throw new TaskFail(why);
                return e;
            }
            if (o["what"] != null)
            {
                string what = ((string)o["what"]).ToLowerInvariant();
                Vec3d eye = EyeAt(bot.ServerPos.XYZ);
                Entity best = null;
                double bd = double.MaxValue;
                foreach (Entity e in sapi.World.GetEntitiesAround(bot.ServerPos.XYZ, (float)r, (float)Math.Max(8, r / 2), en => IsWildGame(en, what)))
                {
                    int rays = 0;
                    double d = e.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                    if (d < bd && EntitySeen(eye, e, ref rays))
                    {
                        bd = d;
                        best = e;
                    }
                }
                if (best == null) throw new TaskFail("no wild " + what + " in sight within " + (int)r + " m (kept animals only by number: animals look=true, then shoot animal=<id>)");
                return best;
            }
            if (o["x"] != null || o["pos"] != null)
            {
                point = TargetOf(o);
                return null;
            }
            throw new TaskFail("at what? animal=<id>, what=<kind> or x= y= z=");
        }

        IEnumerable<object> ShootSkill(JObject o)
        {
            string want = ((string)o["with"])?.ToLowerInvariant();
            string kind = RangedReady(want);
            if (kind == null) throw new TaskFail(RangedLack(want));
            double r = Math.Max(4, Math.Min(48, (double?)o["r"] ?? 32));
            Vec3d point;
            Entity target = ShootTarget(o, r, out point);
            // Hungry, no shot at a beast that fights back hard: it charges (Hunting.cs HungryForFight; risk=true takes it on).
            string hungry = target != null && target.Alive && !((bool?)o["risk"] ?? false) && StrongGame(target) ? HungryForFight() : null;
            if (hungry != null) throw new TaskFail(target.Code.Path + " #" + target.EntityId + " fights back and " + hungry + " (risk=true to take it on)");
            int n = Math.Max(1, Math.Min(12, (int?)o["n"] ?? (target != null ? 6 : 1)));
            bool pick = (bool?)o["retrieve"] ?? true;
            var tally = new ShotTally();
            string name = target != null ? target.Code.Path + " #" + target.EntityId : "the mark at " + P(point);
            Progress("shooting at " + name + " with a " + kind);
            for (int k = 0; k < n; k++)
            {
                if (target != null && !target.Alive) break;
                if (AmmoCount(kind) == 0)
                {
                    // A thrown spear lying near: fetched, as a player runs to pick it up.
                    if (kind == "spear") foreach (object s in PickShots(LyingShots(bot.ServerPos.XYZ, 40, false), tally)) yield return s;
                    if (AmmoCount(kind) == 0 || !HasWeapon(kind)) break;
                }
                var shot = new Shot();
                foreach (object s in Loose(kind, target, point, shot)) yield return s;
                tally.Shots.Add(shot);
                if (!shot.Loosed)
                {
                    // Out of sight or of reach: nearer, for a creature, as a player steps up; the way blocked: a step aside.
                    if (target == null || k == n - 1) break;
                    Vec3d to = target.ServerPos.XYZ;
                    double stop = Math.Min(RangeOf(kind) * 0.6, Math.Max(4, HorizDist(bot.ServerPos.XYZ, to) * 0.6));
                    IEnumerator<object> walk = WalkTo(to, stop, 15).GetEnumerator();
                    double nextCheck = Seconds + 1;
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
                        if (!target.Alive) break;
                        if (Seconds > nextCheck)
                        {
                            nextCheck = Seconds + 0.5;
                            if (AimNow(kind, target).WhyNot == null) break;
                        }
                    }
                    continue;
                }
                Progress((shot.Hit ? "hit " : "missed ") + name + (shot.Killed ? ", dead" : ""));
                if (target == null && shot.Hit) break;
                yield return 0.3;
            }
            if (pick) foreach (object s in PickShots(LyingOf(tally), tally)) yield return s;
            if (tally.Loosed == 0)
                throw new TaskFail(name + ": " + ShotsText(tally, kind));
            job.Status = (target != null ? (target.Alive ? (tally.Hits > 0 ? "wounded " : "missed ") + name + " (still alive" + (tally.Hits > 0 ? ", health " + N(Math.Round(HealthOf(target), 1)) : "") + ")"
                    : "killed " + name + " (hunt animal=" + target.EntityId + " butchers it)")
                    : (tally.Hits > 0 ? "hit " : "missed ") + name)
                + "; " + ShotsText(tally, kind);
        }

        IEnumerable<object> RetrieveSkill(JObject o)
        {
            double r = Math.Max(4, Math.Min(64, (double?)o["r"] ?? 32));
            bool all = (bool?)o["all"] ?? false;
            List<Entity> lying = LyingShots(bot.ServerPos.XYZ, r, all);
            if (lying.Count == 0)
            {
                job.Status = "no " + (all ? "arrows, stones or spears" : "arrows, stones or spears of mine") + " lying within " + (int)r + " m" + (all ? "" : " (all=true: anyone's)");
                yield break;
            }
            var tally = new ShotTally();
            var kinds = new Dictionary<string, int>();
            foreach (Entity e in lying)
            {
                string c = CodeOf((e as IProjectile)?.ProjectileStack) ?? e.Code.Path;
                int had;
                kinds.TryGetValue(c, out had);
                kinds[c] = had + 1;
            }
            foreach (object s in PickShots(lying, tally)) yield return s;
            job.Status = "lying: " + Summary(kinds) + "; picked up " + tally.Picked
                + (tally.NotPicked.Count > 0 ? "; left: " + string.Join("; ", tally.NotPicked.ToArray()) : "") + "; " + CarriedText();
        }
    }
}
