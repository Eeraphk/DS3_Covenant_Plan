using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace EmberAtlas
{
    // Bands select the branch and its icons. Event windows come from the planner.
    internal sealed class CalendarBand
    {
        public readonly int Start,End;
        public readonly string Title;
        public readonly string[] Keys;
        public readonly Item[] Icons;
        readonly bool shade,trial;
        public CalendarBand(Quest story,string[] row,Itinerary book)
        {
            Start=int.Parse(row[1])-1;End=int.Parse(row[2])-1;
            Keys=row[3].Split(',');Title=row[4];
            shade=story.Id=="Q15";
            trial=shade && Keys.Any(k=>k.StartsWith("shadeStart"));
            Icons=row[5]=="-"?new Item[0]:row[5].Split(',').Select(name=>
                story.Rewards.Select(id=>book.Catalog.ById[id]).Single(i=>i.Name==name)).ToArray();
            if(Start<0 || End<Start || End>=QuestCalendar.Stages[story.Edition].Length ||
                Keys.Any(k=>!book.Roads.ContainsKey(k)) || string.IsNullOrWhiteSpace(Title))
                throw new InvalidDataException("支线日历区间异常 "+story.Id);
        }

        public Road[] Steps(QuestState state)=>state.Chain.Where(r=>Keys.Contains(r.Id)).ToArray();
        // The last action selects the branch (e.g. summon vs. invasion).
        public bool Applies(Road[] chain)
        {
            if(shade && trial!=chain.Any(n=>n.Id=="shadeStart1")) return false;
            return trial?chain.Any(n=>Keys.Contains(n.Id)):chain.Any(n=>n.Id==Keys.Last());
        }
    }

    internal sealed class QuestCalendar
    {
        // The painter and the Friede shop visit return to another chapter.
        public static string EditionOf(QuestState story,Road node)
        {
            if(node==null) return story.Story.Edition;
            switch(JourneyStage.Region(node.Fire))
            {
                case "艾雷德尔绘画世界":return "绘画世界";
                case "聚集地":case "环印城":return "环印城";
                default:return "游戏本体";
            }
        }
        internal static readonly Dictionary<string,string[]> Stages=new Dictionary<string,string[]> {
            {"游戏本体",new[]{"灰烬墓地","洛斯里克高墙","不死聚落","活祭品之路","幽邃教堂","卡萨斯地下墓地","冷冽谷伊鲁席尔","伊鲁席尔地下监牢","洛斯里克城","古龙顶端","初始之火的火炉"}},
            {"绘画世界",new[]{"雪原","鸦村","绘画底层","艾雷德尔礼拜堂"}},
            {"环印城",new[]{"聚集地","推土塔残骸","环状墙内侧","环印城市街","公墓","费莲诺尔寝房"}}
        };
        readonly Dictionary<string,List<CalendarBand>> bands=new Dictionary<string,List<CalendarBand>>();
        readonly HashSet<string> actions=new HashSet<string>();
        public bool HasAction(string key)=>actions.Contains(key);
        public QuestCalendar(Itinerary book)
        {
            var stories=book.Quests.ToDictionary(q=>q.Id);
            foreach(var story in stories.Values) bands.Add(story.Id,new List<CalendarBand>());
            foreach(var row in Tables.Read("calendar",6))
            {
                var band=new CalendarBand(stories[row[0]],row,book);
                bands[row[0]].Add(band);
                actions.UnionWith(band.Keys);
            }
            foreach(var story in stories.Values)
                For(story.Id,story.Chain.Select(k=>book.Roads[k]).ToArray());
        }
        public CalendarBand[] For(string id,Road[] chain)
        {
            var visible=bands[id].Where(b=>b.Applies(chain)).OrderBy(b=>b.Start).ToArray();
            if(chain.Any(n=>visible.Count(b=>b.Keys.Contains(n.Id))!=1) ||
                visible.Skip(1).Where((b,i)=>b.Start<=visible[i].End).Any())
                throw new InvalidDataException("支线日历步骤缺失或重叠 "+id);
            return visible;
        }
    }
}
