using System;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.API.Util;
using Vintagestory.ServerMods;
using Vintagestory.ServerMods.NoObf;

namespace ClaudeBot
{
    /// <summary>
    /// Quick preview of the whole world for the panel's map (11.11: «превью карта должна быть быстрой, а не
    /// долгой») without generating chunks. The game's world generator first draws cheap noise maps per region (GenMaps:
    /// oceans, landforms, climate, forest, upheaval); here the same layers are built again with the world's own seed and
    /// settings (own instances: the game's are not thread safe) and sampled one point per preview pixel.
    ///
    /// The panel asks by an empty file claudebots/mappreview/in/&lt;L&gt;_&lt;tx&gt;_&lt;tz&gt;.req: a tile of 256 x 256 pixels, 2^L blocks
    /// per pixel, its top left corner at block (tx, tz) * 256 * 2^L. The newest request is done first, on one background
    /// thread. The answer is out/&lt;L&gt;_&lt;tx&gt;_&lt;tz&gt;.bin: header «VSPV», int version, long seed, int L, tx, tz, size; then per
    /// pixel 8 bytes: oceanicity (0..255, blurred like the game's ocean map), landform index, temperature and rain of the
    /// climate map (0..255, unscaled), forest (0..255), 0, upheaval shift (int16, blocks x 16; negative raises the land).
    /// meta.json (seed, world sizes, sea level, landform codes and their TerrainYThresholds) is written once per start;
    /// the file «alive» is touched every 5 s while the server runs. The panel (claudebot/admin/worldmap.py) turns this into
    /// a picture: land height from the landform thresholds and the ocean/upheaval shift, as GenTerra does it, minus the
    /// 3D noise.
    /// </summary>
    public class MapPreviewSystem : ModSystem
    {
        const int Version = 1;
        const int Size = 256;
        ICoreServerAPI sapi;
        string dir;
        Thread worker;
        volatile bool stop;
        readonly AutoResetEvent wake = new AutoResetEvent(false);
        Layers layers;
        string lastError;

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            dir = Path.Combine(GamePaths.DataPath, "claudebots", "mappreview");
            api.Event.ServerRunPhase(EnumServerRunPhase.RunGame, () =>
            {
                try
                {
                    Directory.CreateDirectory(Path.Combine(dir, "in"));
                    Directory.CreateDirectory(Path.Combine(dir, "out"));
                    layers = new Layers(api);
                    WriteMeta();
                    worker = new Thread(Work) { IsBackground = true, Name = "claudebot-mappreview", Priority = ThreadPriority.BelowNormal };
                    worker.Start();
                    api.Event.RegisterGameTickListener(dt => Alive(), 5000);
                    Alive();
                }
                catch (Exception e)
                {
                    api.Logger.Warning("[ClaudeBot] map preview is off: " + e.Message);
                }
            });
            api.Event.ServerRunPhase(EnumServerRunPhase.Shutdown, () => { stop = true; wake.Set(); });
        }

        void Alive()
        {
            try
            {
                File.WriteAllText(Path.Combine(dir, "alive"), DateTime.UtcNow.ToString("o") + (lastError != null ? "\n" + lastError : ""));
            }
            catch (Exception) { }
            wake.Set();
        }

        void WriteMeta()
        {
            var wm = sapi.WorldManager;
            var sb = new StringBuilder();
            sb.Append("{\"version\":").Append(Version)
              .Append(",\"seed\":").Append(wm.Seed)
              .Append(",\"world\":\"").Append(sapi.World.SavegameIdentifier).Append('"')
              .Append(",\"mapX\":").Append(wm.MapSizeX).Append(",\"mapY\":").Append(wm.MapSizeY).Append(",\"mapZ\":").Append(wm.MapSizeZ)
              .Append(",\"seaLevel\":").Append(TerraGenConfig.seaLevel)
              .Append(",\"oceanicityFac\":").Append(F(layers.OceanicityFac))
              .Append(",\"landforms\":[");
            var lf = NoiseLandforms.landforms.LandFormsByIndex;
            for (int i = 0; i < lf.Length; i++)
            {
                if (i > 0) sb.Append(',');
                sb.Append("{\"code\":\"").Append(lf[i].Code.Path).Append("\",\"y\":[");
                float[] th = lf[i].TerrainYThresholds;
                for (int y = 0; th != null && y < th.Length; y++)
                {
                    if (y > 0) sb.Append(',');
                    sb.Append(F(th[y]));
                }
                sb.Append("]}");
            }
            sb.Append("]}");
            string tmp = Path.Combine(dir, "meta.json.tmp");
            File.WriteAllText(tmp, sb.ToString());
            Move(tmp, Path.Combine(dir, "meta.json"));
        }

        static string F(float v) => v.ToString("0.####", System.Globalization.CultureInfo.InvariantCulture);

        static void Move(string from, string to)
        {
            if (File.Exists(to)) File.Delete(to);
            File.Move(from, to);
        }

        void Work()
        {
            while (!stop)
            {
                string req = null;
                try
                {
                    DateTime best = DateTime.MinValue;
                    foreach (var f in Directory.GetFiles(Path.Combine(dir, "in"), "*.req"))
                    {
                        DateTime t = File.GetLastWriteTimeUtc(f);
                        if (t > best) { best = t; req = f; }
                    }
                }
                catch (Exception) { req = null; }
                if (req == null)
                {
                    wake.WaitOne(1000);
                    continue;
                }
                string name = Path.GetFileNameWithoutExtension(req);
                try
                {
                    string[] p = name.Split('_');
                    int L = int.Parse(p[0]), tx = int.Parse(p[1]), tz = int.Parse(p[2]);
                    if (L < 0 || L > 12) throw new ArgumentException("level " + L);
                    byte[] data = layers.Tile(L, tx, tz, Size);
                    string tmp = Path.Combine(dir, "out", name + ".tmp");
                    using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write))
                    using (var w = new BinaryWriter(fs))
                    {
                        w.Write(Encoding.ASCII.GetBytes("VSPV"));
                        w.Write(Version);
                        w.Write((long)sapi.WorldManager.Seed);
                        w.Write(L); w.Write(tx); w.Write(tz); w.Write(Size);
                        w.Write(data);
                    }
                    Move(tmp, Path.Combine(dir, "out", name + ".bin"));
                    lastError = null;
                }
                catch (Exception e)
                {
                    lastError = name + ": " + e.GetType().Name + " " + e.Message;
                    sapi.Logger.Warning("[ClaudeBot] map preview " + lastError);
                }
                try { File.Delete(req); } catch (Exception) { }
            }
        }

        /// <summary>The generator's map layers, own instances with the world's seed and settings (as GenMaps.initWorldGen).</summary>
        sealed class Layers
        {
            readonly MapLayerBase ocean;        // unblurred (MapLayerOceans), 32 blocks per pixel
            readonly MapLayerBase upheaval;     // unblurred (MapLayerPerlinUpheavel), 32 blocks per pixel
            readonly LandformPick landforms;    // 16 blocks per pixel
            readonly MapLayerBase forest;       // 32 blocks per pixel, needs the climate as its input map
            readonly NoiseClimate climate;
            readonly NormalizedSimplexNoise wobbleX, wobbleZ, geoUpheaval;
            readonly float wobble;
            internal readonly float OceanicityFac;

            internal Layers(ICoreServerAPI api)
            {
                var wm = api.WorldManager;
                long seed = wm.Seed;
                ITreeAttribute cfg = wm.SaveGame.WorldConfiguration;
                float tempMul = StringUtil.ToFloat(cfg.GetString("globalTemperature", "1"), 1f);
                float rainMul = StringUtil.ToFloat(cfg.GetString("globalPrecipitation", "1"), 1f);
                int polar = StringUtil.ToInt(cfg.GetString("polarEquatorDistance", "50000"), 50000);
                float landcover = StringUtil.ToFloat(cfg.GetString("landcover", "1"), 1f);
                float oceanScaleMul = StringUtil.ToFloat(cfg.GetString("oceanscale", "1"), 1f);
                float landformScale = StringUtil.ToFloat(cfg.GetString("landformScale", "1.0"), 1f);
                if (cfg.GetString("worldClimate", "realistic") == "realistic")
                {
                    int min = 6, max = 14;
                    switch (cfg.GetString("startingClimate", null))
                    {
                        case "hot": min = 28; max = 32; break;
                        case "warm": min = 19; max = 23; break;
                        case "cool": min = -5; max = 1; break;
                        case "icy": min = -15; max = -10; break;
                    }
                    var real = new NoiseClimateRealistic(seed, (double)wm.MapSizeZ / TerraGenConfig.climateMapScale / TerraGenConfig.climateMapSubScale, polar, min, max);
                    real.GeologicActivityStrength = StringUtil.ToFloat(cfg.GetString("geologicActivity", null), 0.05f);
                    climate = real;
                }
                else climate = new NoiseClimatePatchy(seed);
                climate.rainMul = rainMul;
                climate.tempMul = tempMul;

                // Land that the game forces near the spawn (GenMaps.requireLandAt) and the old-world spawn offset.
                var gm = api.ModLoader.GetModSystem<GenMaps>();
                object requireLandAt = typeof(GenMaps).GetField("requireLandAt").GetValue(gm);
                bool old = GameVersion.IsLowerVersionThan(wm.SaveGame.CreatedGameVersion, "1.20.0-pre.14");
                // GetOceanMapGen takes a List<XZ>: called by reflection (the mod compiler does not see List in API signatures)
                var oceanGen = (MapLayerBase)typeof(GenMaps).GetMethod("GetOceanMapGen")
                    .Invoke(null, new object[] { seed + 1873, landcover, TerraGenConfig.oceanMapScale, oceanScaleMul, requireLandAt, old });
                ocean = Parent(oceanGen);
                upheaval = Parent(GenMaps.GetGeoUpheavelMapGen(seed + 873, TerraGenConfig.geoUpheavelMapScale));
                forest = GenMaps.GetForestMapGen(seed + 2, TerraGenConfig.forestMapScale);
                // GenMaps.GetLandformMapGen(seed + 4) is MapLayerLandforms(seed + 4 + 12) — not built here: its NoiseLandforms
                // reloads the game's static landforms, and its pick writes WeightTmp into them (e35, below).
                landforms = new LandformPick(seed + 4 + 12, climate,
                    TerraGenConfig.landformMapScale * landformScale * Math.Max(1f, wm.MapSizeY / 256f));
                // climate wobble: MapLayerPerlinWobble(seed + 1 + 2, …, 6 octaves, 0.7, climateMapWobbleScale, scale * 0.15)
                wobble = TerraGenConfig.climateMapWobbleScale * 0.15f;
                wobbleX = NormalizedSimplexNoise.FromDefaultOctaves(6, 1.0 / TerraGenConfig.climateMapWobbleScale, 0.7, seed + 3);
                wobbleZ = NormalizedSimplexNoise.FromDefaultOctaves(6, 1.0 / TerraGenConfig.climateMapWobbleScale, 0.7, seed + 3 + 1231296);
                float noiseScale = Math.Max(1f, wm.MapSizeY / 256f);
                double[] freqs = { 0.18181818181818182, 0.4, 48.0 / 55.0, 1.6783216783216783, 2.6666666666666665, 4.8 };
                for (int i = 0; i < freqs.Length; i++) freqs[i] /= noiseScale;
                geoUpheaval = new NormalizedSimplexNoise(new double[] { 55.0, 40.0, 30.0, 15.0, 7.0, 4.0 }, freqs, seed + 9876 + 1);
                OceanicityFac = wm.MapSizeY / 256 * 0.33333f;
            }

            static MapLayerBase Parent(MapLayerBase blurred)
            {
                FieldInfo f = blurred.GetType().GetField("parent", BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public);
                return f != null ? (MapLayerBase)f.GetValue(blurred) : blurred;
            }

            static int At(MapLayerBase layer, int x, int z) => layer.GenLayer(x, z, 1, 1)[0];

            static int Div(int a, int b) => (int)Math.Floor((double)a / b);

            int ClimateAt(int bx, int bz)
            {
                int px = Div(bx, TerraGenConfig.climateMapScale), pz = Div(bz, TerraGenConfig.climateMapScale);
                int num = (int)Math.Ceiling(wobble);
                int dx = (int)(wobble * wobbleX.Noise(px + num, pz + num));
                int dz = (int)(wobble * wobbleZ.Noise(px + num, pz + num));
                double qx = px + dx - num + num / 2, qz = pz + dz - num + num / 2;
                return climate.GetLerpedClimateAt(qx / TerraGenConfig.climateMapSubScale, qz / TerraGenConfig.climateMapSubScale);
            }

            internal byte[] Tile(int L, int tx, int tz, int size)
            {
                long step = 1L << L;
                long x0 = (long)tx * size * step, z0 = (long)tz * size * step;
                var oceanRaw = new int[size * size];
                var outb = new byte[size * size * 8];
                var inMap = new IntDataMap2D { Data = new int[1], Size = 1 };
                var outMap = new IntDataMap2D { Data = new int[1], Size = 1 };
                forest.SetInputMap(inMap, outMap);
                for (int j = 0; j < size; j++)
                {
                    for (int i = 0; i < size; i++)
                    {
                        int bx = (int)(x0 + i * step + step / 2), bz = (int)(z0 + j * step + step / 2);
                        int k = j * size + i, o = k * 8;
                        oceanRaw[k] = At(ocean, Div(bx, TerraGenConfig.oceanMapScale), Div(bz, TerraGenConfig.oceanMapScale)) & 0xFF;
                        int clim = ClimateAt(bx, bz);
                        inMap.Data[0] = clim;
                        int fo = At(forest, Div(bx, TerraGenConfig.forestMapScale), Div(bz, TerraGenConfig.forestMapScale));
                        int lf = landforms.At(Div(bx, TerraGenConfig.landformMapScale), Div(bz, TerraGenConfig.landformMapScale));
                        int up = At(upheaval, Div(bx, TerraGenConfig.climateMapScale), Div(bz, TerraGenConfig.climateMapScale));
                        // GenTerra.ComputeOceanAndUpheavalDistY (without its small distortion of the position)
                        float n = (float)geoUpheaval.Noise(bx / 400.0, bz / 400.0) * 0.9f;
                        float upShift = up * Math.Min(0f, 0.5f - n);
                        outb[o + 1] = (byte)Math.Clamp(lf, 0, 255);
                        outb[o + 2] = (byte)((clim >> 16) & 0xFF);
                        outb[o + 3] = (byte)((clim >> 8) & 0xFF);
                        outb[o + 4] = (byte)Math.Clamp(fo, 0, 255);
                        short s = (short)Math.Clamp((int)Math.Round(upShift * 16f), short.MinValue, short.MaxValue);
                        outb[o + 6] = (byte)(s & 0xFF);
                        outb[o + 7] = (byte)((s >> 8) & 0xFF);
                    }
                }
                // The game blurs the ocean map by a box of 5 pixels (32 blocks each): the same span in preview pixels.
                int r = (int)Math.Round(2.0 * TerraGenConfig.oceanMapScale / step);
                int[] blurred = r > 0 ? Blur(oceanRaw, size, r) : oceanRaw;
                for (int k = 0; k < blurred.Length; k++) outb[k * 8] = (byte)Math.Clamp(blurred[k], 0, 255);
                return outb;
            }

            /// <summary>
            /// MapLayerLandforms.GenLayer for one pixel and NoiseLandforms.GetLandformIndexAt, with the weights kept here.
            /// e35 (12.11 Проба 22:44, tiles 5_7_3 and 5_8_1: IndexOutOfRangeException): the game's pick stores each
            /// variant's weight for this spot in the shared static landforms (LandformVariant.WeightTmp), sums them, then
            /// walks them again; the server's chunk generation writing the same fields at the same time left the walk
            /// short of the sum, and it read Variants[Length]. It also had the preview disturb the game's own terrain
            /// pick. Here the landforms are only read.
            /// </summary>
            sealed class LandformPick : NoiseBase
            {
                readonly NoiseClimate climate;
                readonly NormalizedSimplexNoise noiseX, noiseZ;
                readonly float wobble, scale;
                double[] weights = new double[0];

                internal LandformPick(long seed, NoiseClimate climate, float scale) : base(seed)
                {
                    this.climate = climate;
                    this.scale = scale;
                    float f = 2f * TerraGenConfig.landformMapScale;
                    wobble = TerraGenConfig.landformMapScale * 1.5f;
                    noiseX = NormalizedSimplexNoise.FromDefaultOctaves(2, (double)(1f / f), (double)0.9f, seed + 2);
                    noiseZ = NormalizedSimplexNoise.FromDefaultOctaves(2, (double)(1f / f), (double)0.9f, seed + 1231296);
                }

                internal int At(int x, int z)
                {
                    int dx = (int)(wobble * noiseX.Noise(x, z) * 1.2000000476837158);
                    int dz = (int)(wobble * noiseZ.Noise(x, z) * 1.2000000476837158);
                    int ux = x + dx, uz = z + dz;
                    int clim = climate.GetLerpedClimateAt(ux / TerraGenConfig.climateMapScale, uz / TerraGenConfig.climateMapScale);
                    int rain = (clim >> 8) & 0xFF;
                    int temp = Climate.GetScaledAdjustedTemperature((clim >> 16) & 0xFF, 0);
                    return Index(ux, uz, temp, rain);
                }

                static bool Fits(LandformVariant v, int temp, int rain) =>
                    !v.UseClimateMap || (rain - GameMath.Clamp(rain, v.MinRain, v.MaxRain) == 0
                        && (float)temp - GameMath.Clamp((float)temp, v.MinTemp, v.MaxTemp) == 0f);

                int Index(int ux, int uz, int temp, int rain)
                {
                    LandformVariant[] all = NoiseLandforms.landforms.Variants;
                    int parent = Parent((int)(ux / scale), (int)(uz / scale), temp, rain, all);
                    LandformVariant[] mutations = parent >= 0 && parent < all.Length ? all[parent].Mutations : null;
                    if (mutations != null && mutations.Length != 0)
                    {
                        InitPositionSeed(ux / 2, uz / 2);
                        float left = NextInt(101) / 100f;
                        for (int i = 0; i < mutations.Length; i++)
                        {
                            if (!Fits(mutations[i], temp, rain)) continue;
                            left -= mutations[i].Chance;
                            if (left <= 0f) return mutations[i].index;
                        }
                    }
                    return parent;
                }

                int Parent(int xpos, int zpos, int temp, int rain, LandformVariant[] all)
                {
                    InitPositionSeed(xpos, zpos);
                    if (weights.Length != all.Length) weights = new double[all.Length];
                    double sum = 0;
                    for (int i = 0; i < all.Length; i++)
                    {
                        weights[i] = Fits(all[i], temp, rain) ? all[i].Weight : 0.0;
                        sum += weights[i];
                    }
                    double left = sum * NextInt(10000) / 10000.0;
                    for (int i = 0; i < all.Length; i++)
                    {
                        left -= weights[i];
                        if (left <= 0.0) return all[i].index;
                    }
                    return all.Length > 0 ? all[all.Length - 1].index : 0;
                }
            }

            static int[] Blur(int[] a, int size, int r)
            {
                var tmp = new int[a.Length];
                var res = new int[a.Length];
                for (int j = 0; j < size; j++)
                    for (int i = 0; i < size; i++)
                    {
                        int s = 0, n = 0;
                        for (int d = -r; d <= r; d++)
                        {
                            int q = i + d;
                            if (q < 0 || q >= size) continue;
                            s += a[j * size + q]; n++;
                        }
                        tmp[j * size + i] = s / n;
                    }
                for (int j = 0; j < size; j++)
                    for (int i = 0; i < size; i++)
                    {
                        int s = 0, n = 0;
                        for (int d = -r; d <= r; d++)
                        {
                            int q = j + d;
                            if (q < 0 || q >= size) continue;
                            s += tmp[q * size + i]; n++;
                        }
                        res[j * size + i] = s / n;
                    }
                return res;
            }
        }
    }
}
