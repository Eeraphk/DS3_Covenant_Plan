using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    // Q01..Q34 follow the original workbook. A reference is not a scheduled action.
    internal sealed class Quest
    {
        public readonly string Id,Title,Guide,Caution,Edition;
        public readonly HashSet<string> Nodes;
        public readonly string[] Chain;
        public readonly HashSet<int> Rewards=new HashSet<int>();
        public Quest(string[] fields,int number,IEnumerable<Pickup> drops)
        {
            Id="Q"+number.ToString("00");
            Edition=number<=24?"游戏本体":number<=27?"绘画世界":"环印城";
            Title=fields[0]; Nodes=new HashSet<string>(fields[1].Split(','));
            Chain=fields[5].Split(','); Nodes.UnionWith(Chain);
            Guide=fields[2];Caution=fields[3];
            // Bind to stable rewards even after a prerequisite is marked complete.
            // Map-wide gates (e.g. the Ringed City swamp) need explicit item names.
            if(fields[4]=="-") return;
            foreach(var key in fields[4].Split(','))
            {
                bool byGate=key.StartsWith("@");
                var matches=drops.Where(d=>byGate?d.Gates.Contains(key.Substring(1)):d.Item.Name==key).ToArray();
                if(matches.Length==0 || !byGate && matches.Length!=1)
                    throw new System.IO.InvalidDataException("支线奖励缺失或同名，请核对获取步骤 "+Title+" "+key);
                Rewards.UnionWith(matches.Select(d=>d.Item.Id));
            }
        }

        public bool Includes(Step step)=>step.Item==null?Nodes.Contains(step.Key):Rewards.Contains(step.Item.Id);
    }
}
