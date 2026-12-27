using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Collections.Generic;
using System.Text;

namespace EmberAtlas
{
    internal struct Reward
    {
        public readonly int Offset, Bit, Id;
        public readonly string Source;
        public Reward(int offset,int bit,int id,string source="奖励领取")
        { Offset=offset; Bit=bit; Id=id; Source=source; }

        // A block comprises ten 128-byte groups. Each group covers 1,000
        // flags. Bit 0 of a group is the high bit of its first little-endian word.
        internal static Reward Flag(int block,int flag,int id,string label)
        {
            int group=flag/1000, index=flag%1000;
            int word=block*1280+group*128+4*(index/32);
            int bit=31-index%32;
            return new Reward(word+bit/8,bit%8,id,label);
        }
        public bool IsSet(byte[] b,int origin) => (b[origin+Offset] & (1<<Bit))!=0;
    }

    internal static class Rewards
    {
        // Area number of the pickup event -> event block in the PC save.
        private static readonly Dictionary<int,int> Blocks=new Dictionary<int,int> {
            {5300,69},{5301,70},{5310,71},{5320,73},{5330,75},{5341,77},{5350,78},
            {5370,81},{5380,82},{5390,83},{5400,84},{5450,86},{5500,89},{5510,90}
        };
        public static readonly List<Reward> Known=Load();
        static List<Reward> Load()
        {
            var results=new List<Reward> {
                Reward.Flag(0,6711,5040000,"誓约奖励领取"),
                Reward.Flag(0,6721,6360000,"誓约奖励领取"),
                Reward.Flag(0,6722,22090000,"誓约奖励领取"),
                Reward.Flag(0,6722,0x20000000+20190,"誓约奖励领取"),
                Reward.Flag(0,6732,13110000,"誓约奖励领取"),
                Reward.Flag(0,6761,0x20000000+20580,"誓约奖励领取"),
                Reward.Flag(0,6762,13100000,"誓约奖励领取"),
                // 5000xxxx uses block 67 on this version. Verified separately
                // against the 50002xxx boss lots, not by extrapolating map blocks.
                Reward.Flag(67,6190,0x20000000+20590,"安里赠礼"),
                Reward.Flag(67,6073,0x20000000+20610,"霍克伍德赠礼"),
                Reward.Flag(67,6120,0x20000000+20180,"葛雷瑞特赠礼"),
                Reward.Flag(67,6130,0x20000000+20230,"欧贝克赠礼"),
                Reward.Flag(67,6131,0x20000000+20290,"欧贝克赠礼"),
                Reward.Flag(67,6550,0x20000000+21000,"芙莉德赠礼")
            };
            // Unique, named pickups matched by item AND area. Do not infer the
            // rest of a set, a random drop, a vendor purchase or a boss trade.
            using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("EmberAtlas.Catalog.pickups.v1.tsv"))
            using(var reader=new StreamReader(stream,Encoding.ASCII))
            {
                string line;
                var seen=new HashSet<int>();
                while ((line=reader.ReadLine())!=null)
                {
                    var col=line.Split('\t');
                    int code=int.Parse(col[0]), block;
                    int id=int.Parse(col[1],NumberStyles.HexNumber,CultureInfo.InvariantCulture);
                    if (col.Length!=2 || !Blocks.TryGetValue(code/10000,out block) || !seen.Add(code))
                        throw new InvalidDataException("拾取记录索引无效。");
                    results.Add(Reward.Flag(block,code%10000,id,"固定地点拾取"));
                }
            }
            return results;
        }
    }
}
