using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    internal sealed class QuestGuide
    {
        public readonly QuestState Story;
        public readonly Road Node;
        public readonly Step Before;
        public readonly bool Verify;
        public QuestGuide(QuestState story,Road node,bool verify,Step before=null)
        { Story=story;Node=node;Verify=verify;Before=before; }
        public int Priority=>!Story.AtRisk(Node)?2:Story.RequiredSteps.Contains(Node)?0:1;
        public int Rank=>Verify?3:Before!=null?4:Priority;
    }

    internal sealed partial class Planner
    {
        // Read the finished route, including optional insertions. Never reorder its steps.
        public QuestGuide NextQuest()
        {
            if(player==null || EmptyTracking) return null;
            var steps=Steps.Where(s=>s.Lap==First && !s.Done && !s.Deferred).ToList();
            var order=steps.Select((s,i)=>new {s.Key,i}).ToDictionary(x=>x.Key,x=>x.i);
            int Index(string key)=>order.TryGetValue(key,out var i)?i:int.MaxValue;
            var choices=new List<QuestGuide>();
            foreach(var story in Stories)
            {
                if(story.Spare || story.Complete || story.Settled) continue;
                if(story.NeedsCheck)
                    foreach(var check in story.FullChain.Where(story.PendingCheck))
                        choices.Add(new QuestGuide(story,check,true));
                var n=story.Next;
                if(n==null || !story.Active(n) || Passed(n.Id) || story.PendingCheck(n)) continue;
                var step=Scheduled(n);
                if(step==null || step.Done || step.Deferred) continue;
                if(step.Review || Life(story,n).Check)
                {
                    choices.Add(new QuestGuide(story,n,true));
                    continue;
                }
                if(story.Ready)
                {
                    choices.Add(new QuestGuide(story,n,false));
                    continue;
                }
                var needs=new HashSet<string>();
                void Visit(Step child)
                {
                    foreach(var key in child.Predecessors)
                        if(order.TryGetValue(key,out int index) && needs.Add(key)) Visit(steps[index]);
                }
                Visit(step);
                var first=steps.FirstOrDefault(s=>needs.Contains(s.Key));
                if(first!=null)
                {
                    bool verify=first.Review || Conflicting(first.Key) ||
                        Stories.Any(q=>q.ThisRound && q.Focus.Any(r=>DueBefore(q,r,first.Key)));
                    choices.Add(new QuestGuide(story,n,verify,first));
                }
            }
            return choices.OrderBy(c=>c.Rank).ThenBy(c=>c.Priority).ThenBy(c=>Index(c.Node.Id))
                .ThenBy(c=>c.Story.Story.Id,System.StringComparer.Ordinal).FirstOrDefault();
        }
    }
}
