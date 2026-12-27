using System;
using System.Linq;

namespace EmberAtlas
{
    // These are cumulative thresholds in the game, never the player's donation
    // history. A second reward at the same threshold costs no additional items.
    internal sealed class Offering
    {
        public readonly string Key;
        public readonly int Pact, Material, First;
        public readonly int[] Last;
        private Offering(string key,int pact,int material,int first,params int[] last)
        {
            Key=key; Pact=pact; Material=material; First=first; Last=last;
        }
        internal static readonly Offering[] All={
            new Offering("concord",0x20002710,0x40000174,0x20004f6a,0x4036cb58), // 暗月之剑
            new Offering("swordgrass",0x20002724,0x4000016e,0x00610bc0,0x20004ede,0x01511110), // 法兰守卫
            new Offering("dregs",0x2000272e,0x4000016f,0x4013f948,0x00c80af0), // 吞噬神明的守护人
            new Offering("sunlight",0x20002738,0x40000177,0x40365df8,0x40362f18), // 太阳战士
            new Offering("shackle",0x20002742,0x40000176,0x004ce780,0x4025b070), // 累积者
            new Offering("tongue",0x20002760,0x40000175,0x20005064,0x00c7e3e0), // 罗莎莉亚的指头
            new Offering("spear",0x2000276a,0x4000017b,0x4000086f,0x4000028b)  // 教堂之枪
        };
        public static Offering For(int id)
        {
            if(id==0x60000010) id=0x40000175; // Proper Bow requires a Pale Tongue
            return Array.Find(All,o=>id==o.Pact || id==o.Material || id==o.First || o.Last.Contains(id));
        }
        public static bool IsMaterial(int id) => Array.Exists(All,o=>o.Material==id);
    }
}
