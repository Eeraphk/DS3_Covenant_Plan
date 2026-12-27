using System;
using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    // One coordinate system for the fire strip, task cards and deadline labels.
    // All layers share pixel edges. Region units preserve logical locations across resizes.
    internal sealed class TravelScale
    {
        public const double CardPitch=122;
        public readonly JourneyStage.Point[][] Groups;
        public readonly double[] Edges;
        public readonly Tick[][] Ticks;
        readonly Planner planner;
        readonly Dictionary<string,Tick> fires=new Dictionary<string,Tick>();
        readonly Dictionary<string,Tick> milestones=new Dictionary<string,Tick>();
        readonly Dictionary<string,(Tick tick,int slot)> branches=new Dictionary<string,(Tick,int)>();

        internal sealed class Tick
        {
            public double Left;
            public readonly int Region,Index;
            // The first slot holds the fire name, subsequent slots are continuations
            // within that fire. Never push the next card into an unrelated stop.
            public readonly List<double> Widths=new List<double>();
            public Tick(int region,int index,double width)
            { Region=region;Index=index;Widths.Add(width); }
            public double Width=>Widths.Sum();
            public double Center(int slot)=>Left+Widths.Take(slot).Sum()+Widths[slot]/2;
        }

        public TravelScale(Planner route,string edition,double regionWidth)
        {
            planner=route;
            Groups=Enumerable.Range(0,QuestCalendar.Stages[edition].Length)
                .Select(i=>route.Progress.Points(edition,i)).ToArray();
            Ticks=new Tick[Groups.Length][];
            Edges=new double[Groups.Length+1];
            for(int i=0;i<Groups.Length;i++)
            {
                var points=Groups[i];
                Ticks[i]=new Tick[points.Length];
                double width=Math.Max(points.Length>=8?124:140,Math.Ceiling(regionWidth*1.3/points.Length));
                for(int j=0;j<points.Length;j++)
                {
                    var tick=Ticks[i][j]=new Tick(i,j,width);
                    fires.Add(points[j].Name,tick);
                    if(points[j].Key!="") milestones.Add(points[j].Key,tick);
                }
            }
            // Reserve the busiest row at each fire before filtering. Opening a
            // detail, searching or switching scope cannot reflow the other rows.
            foreach(var story in route.Stories)
            {
                var counts=new Dictionary<Tick,int>();
                foreach(var node in story.FullChain)
                {
                    var tick=Find(route.Stage(node));
                    if(tick==null || Find(node.Fire)==null) continue;
                    counts.TryGetValue(tick,out var slot);
                    counts[tick]=slot+1;
                    if(slot==tick.Widths.Count) tick.Widths.Add(CardPitch);
                    if(node.Id=="healSigil" || node.Id=="saveAnri") branches[node.Id]=(tick,slot);
                }
            }
            foreach(var story in route.Stories)
            {
                var labels=story.FullChain.Where(n=>Find(n.Fire)!=null).Select(n=>route.Marker(story,n))
                    .Where(d=>d.Kind!=LimitKind.None).GroupBy(d=>new {d.Event,d.Label});
                foreach(var group in labels)
                {
                    var target=Endpoint(group.First());
                    if(target.tick==null) continue;
                    // 12 DIP type, full event name, step numbers, padding and a gap.
                    double width=12*group.Key.Label.Length+16*group.Count()+34;
                    var widths=target.tick.Widths;
                    widths[target.slot]=Math.Max(widths[target.slot],width);
                }
            }
            double x=0;
            for(int i=0;i<Groups.Length;i++)
            {
                foreach(var tick in Ticks[i]) { tick.Left=x;x+=tick.Width; }
                Edges[i+1]=x;
            }
        }
        public int Region(double value)=>Math.Max(0,Math.Min(Groups.Length-1,(int)Math.Floor(value)));
        public double Pixels(double value)
        {
            int i=Region(value);
            return Edges[i]+(value-i)*(Edges[i+1]-Edges[i]);
        }
        public double Units(double pixels)
        {
            int i=Region(Array.FindLastIndex(Edges,x=>x<=pixels));
            return i+(pixels-Edges[i])/(Edges[i+1]-Edges[i]);
        }
        public double Center(int region,int fire)=>Units(Ticks[region][fire].Center(0));
        public Tick At(double value)
        {
            var ticks=Ticks[Region(value)];
            double x=Pixels(value);
            return ticks[Math.Max(0,Array.FindLastIndex(ticks,t=>t.Left<=x+.001))];
        }
        Tick Find(string name)
        {
            if(name=="艾雷德尔礼拜所") name="艾雷德尔礼拜堂";
            if(name=="熏烟湖") name="废弃地下墓地";
            return fires.TryGetValue(name,out var tick)?tick:null;
        }
        public double Locate(string name,int fallback)
        {
            var tick=Find(name);
            return tick==null?fallback+.5:Units(tick.Center(0));
        }
        public double Place(Road node)=>Locate(node.Fire,-1);
        public double Stage(Road node)=>Locate(planner.Stage(node),-1);

        // A lockout points to the event. Its safe reference fire and the action
        // location remain separate, including on a return to an earlier map.
        (Tick tick,int slot) Endpoint(QuestLimit limit)
        {
            if(limit.Kind==LimitKind.None) return (null,0);
            if(limit.Event=="tree") return (Find("游魂穴居地"),0);
            if(branches.TryGetValue(limit.Event,out var branch)) return branch;
            if(limit.Event!="awaken" && milestones.TryGetValue(limit.Event,out var tick)) return (tick,0);
            return (Find(limit.Fire),0);
        }
        public double Deadline(QuestLimit limit)
        {
            var target=Endpoint(limit);
            return target.tick==null?-1:Units(target.tick.Center(target.slot));
        }
        public double LabelWidth(QuestLimit limit)
        {
            var target=Endpoint(limit);
            return target.tick==null?0:target.tick.Widths[target.slot]-6;
        }
        public double[] StoryCenters(Road[] chain)
        {
            var counts=new Dictionary<Tick,int>();
            var centers=new double[chain.Length];
            for(int i=0;i<chain.Length;i++)
            {
                var tick=Find(planner.Stage(chain[i]));
                counts.TryGetValue(tick,out var slot);
                centers[i]=tick.Center(slot);
                counts[tick]=slot+1;
            }
            return centers;
        }
        public bool Returns(Road[] chain,Road node)
        {
            int index=Array.IndexOf(chain,node);
            return index>0 && (Place(chain[index-1])<0 || Place(chain[index-1])>Place(node));
        }
    }
}
