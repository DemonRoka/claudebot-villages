using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Config;

namespace ClaudeBot
{
    public partial class StoreCensus
    {
        // A village grows by actual properties, not by enlarging a circle across
        // empty wilderness. Small overlapping tiles share ObjectCells' chunk cache.
        JArray VillageCensusPlaces(JObject village, JObject center)
        {
            var result = new JArray(center.DeepClone());
            var seen = new HashSet<string>();
            Action<int,int,int,int,int?,int?,string> rectangle = (x0,z0,x1,z1,y0,y1,source) => {
                if (x1 < x0 || z1 < z0) return;
                for (int x=x0; x<=x1; x+=32)
                    for (int z=z0; z<=z1; z+=32) {
                        int xx=Math.Min(x+31,x1), zz=Math.Min(z+31,z1);
                        int cx=(x+xx)/2, cz=(z+zz)/2, r=Math.Max(xx-x,zz-z)/2+3;
                        string key=cx+","+cz+","+r+","+y0+","+y1;
                        if (!seen.Add(key)) continue;
                        var tile=new JObject { ["x"]=cx,["z"]=cz,["r"]=r,["source"]=source };
                        if (y0.HasValue && y1.HasValue) {
                            int y=(y0.Value+y1.Value)/2;
                            tile["y"]=y;tile["down"]=y-y0.Value+4;tile["up"]=y1.Value-y+4;
                        }
                        result.Add(tile);
                    }
            };
            string path=Path.Combine(GamePaths.DataPath,"claudebots","buildings.json");
            if (File.Exists(path) && JObject.Parse(File.ReadAllText(path))["boxes"] is JArray boxes)
                foreach (JObject building in boxes) {
                    if ((string)building["village"] != (string)village["name"] || !(building["box"] is JArray b) || b.Count!=6) continue;
                    rectangle((int)b[0],(int)b[2],(int)b[3],(int)b[5],(int)b[1],(int)b[4],"building:"+(string)building["id"]);
                }
            if (village["plots"] is JArray plots)
                foreach (JObject plot in plots)
                    if (plot["area"] is JArray a && a.Count==4)
                        rectangle((int)a[0],(int)a[1],(int)a[2],(int)a[3],null,null,"plot:"+(string)plot["id"]);
            if (village["stores"] is JArray stores)
                foreach (JObject store in stores)
                    if (store["pos"] is JArray p && p.Count==3)
                        rectangle((int)p[0]-3,(int)p[2]-3,(int)p[0]+3,(int)p[2]+3,(int)p[1]-4,(int)p[1]+4,"store:"+(string)store["id"]);
            if (village["projects"] is JArray projects)
                foreach (JObject project in projects) {
                    if ((string)project["state"]=="dropped" || !(project["at"] is JArray p) || p.Count!=3 || !(project["size"] is JArray s) || s.Count<2) continue;
                    if ((string)project["kind"]=="road" || (string)project["kind"]=="takedown") continue;
                    rectangle((int)p[0],(int)p[2],(int)p[0]+(int)s[0]-1,(int)p[2]+(int)s[1]-1,(int)p[1]-4,(int)p[1]+12,"project:"+(string)project["id"]);
                }
            return result;
        }
    }
}
