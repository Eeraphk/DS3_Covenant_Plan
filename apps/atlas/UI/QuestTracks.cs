using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace EmberAtlas
{
    public partial class AtlasWindow
    {
        readonly Dictionary<QuestState,Button> summaries=new Dictionary<QuestState,Button>();
        static string PriorityColor(string role)
        {
            switch(role)
            {
                case "即将错过":case "易错过":return "#FF9282";
                case "限时可选":return "#FFAA61";
                case "待核对":case "待确认":return "#D4B3FF";
                case "必做支线":case "当前必做":case "必做":case "支线提醒":return "#F7CB74";
                case "可选支线":case "可选":case "顺路":return "#84C5E9";
                case "已完成":case "已解锁":case "奖励已齐":return "#8BD6B2";
                case "未解锁":return "#FF9986";
                case "手动确认":case "推断":return "#9DC7FC";
                case "路线取舍":return "#EFC495";
                case "本轮已中断":return "#F39283";
                case "已追加周目":return "#A9C1E5";
                case "未排入本轮":case "手动延后":case "已延后":case "暂未开放":return "#ABA69E";
                default:return "#E4C490";
            }
        }
        static bool Mandatory(QuestState s,Road n)=>s.RequiredSteps.Contains(n);
        string QuestFilter=>CalendarVisible && GuideScope.SelectedIndex>=0?FilterKeys[GuideScope.SelectedIndex]:Position.Section;
        bool Scoped(QuestState s)
        {
            if(Current==null || !s.ThisRound) return false;
            switch(QuestFilter)
            {
                case "":case "must":case "planned":case "urgent":case "review":case "finish":case "gate":return true;
                default:return false;
            }
        }
        Road[] DisplayChain(QuestState s)
        {
            if(!Scoped(s)) return s.FullChain;
            var work=QuestFilter=="must"?s.RequiredSteps:QuestFilter=="review"?FilterSteps(s,"review"):
                s.Check!=null && (QuestFilter=="" || QuestFilter=="finish")?FilterSteps(s,QuestFilter):s.Focus;
            if(QuestFilter=="review") return work;
            return s.FullChain.Where(n=>work.Contains(n)||plan.Passed(n.Id) && !(n.Id=="paleShop" && plan.ShopSkipped)).ToArray();
        }
        string WorkTitle(QuestState s)=>Scoped(s)?s.TitleFor(s.Required?s.RequiredSteps:s.Focus):s.Story.Title;
        string WorkCount(QuestState s)
        {
            if(Current==null) return s.FullChain.Length+" 步";
            if(s.Check!=null && (!s.ThisRound || QuestFilter=="review")) return "待核对";
            if(s.ThisRound && s.Required) return "必做 "+s.RequiredSteps.Length+" 步";
            if(s.ThisRound) return "可选 "+s.Focus.Length+" 步";
            return s.FullChain.Count(n=>plan.Passed(n.Id))+"/"+s.FullChain.Length;
        }
        string Priority(QuestState s,Road n)
        {
            if(Current==null) return "路线预览";
            if(plan.Passed(n.Id)) return "已完成";
            if(s.Settled||s.Spare) return Family(s);
            if(s.PendingCheck(n)) return "待核对";
            if(!s.Active(n)) return "未排入本轮";
            if(s.AtRisk(n)) return Mandatory(s,n)?"即将错过":"限时可选";
            return Mandatory(s,n)?"必做支线":"可选支线";
        }
        static Brush Shade(string color,double strength)
        {
            var rgb=(Color)ColorConverter.ConvertFromString(color);
            return new SolidColorBrush(Color.FromRgb((byte)(rgb.R*strength+12),
                (byte)(rgb.G*strength+10),(byte)(rgb.B*strength+10)));
        }
        Road LocalStep(QuestState story)
        {
            var local=DisplayChain(story).Where(n=>scale.Place(n)>=0).ToArray();
            string key=FilterKeys[GuideScope.SelectedIndex];
            if(Current==null && !PlanFilter(key)) return local.First();
            if(key=="urgent" || key=="must" || key=="review")
                return FilterSteps(story,key).FirstOrDefault(local.Contains)??local.Last();
            return local.Contains(story.Next)?story.Next:local.FirstOrDefault(story.Focus.Contains)??local.Last();
        }
        int Ordinal(QuestState story,Road n)=>Array.IndexOf(DisplayChain(story),n)+1;
        static string ShortAction(QuestState story,Road n)
        {
            switch(n.Id)
            {
                case "rosaria":return "开启寝室";
                case "pledge":return "核对一阶贡献";
                case "pledge30":return "核对二阶贡献";
                case "blackOrb":return "取漆黑眼眸宝珠";
                case "leonEnd":return "完成复仇";
                case "heyselGrub":return "核对蛆人掉落";
                case "eyesPickup":return "取回眼眸";
                case "eyes":return "交付眼眸并对话";
                case "meet":return "教会会见安里";
                case "saveAnri":return "救下安里";
                case "assistAnri":return "协助安里讨伐";
                case "anriSword":return "鲁道斯处领剑";
                case "anriHollow":return "寻找活尸安里";
                case "anriSet":return "买上级骑士套装";
                case "horaceSet":return "买处刑者套装";
                case "leonSet":return "买李奥纳德服装";
                case "hodrickLoot":return "取黄昏套装与盾";
                case "shiraSet":return "回屋取希拉套装";
                case "yoel":return "接纳尤艾尔";
                case "yuria":return "引出力量五次";
                case "paleShop":return "核对商店";
                case "paleSoul":return "取防火女灵魂";
                case "shadeStart1":return "首次临时敌对";
                case "shadePeace1":return "首次赎罪";
                case "shadeStart2":return "再次临时敌对";
                case "shadePeace2":return "再次赎罪";
                case "paleInv":return "法兰首次入侵";
                case "pale2":return "第二次入侵";
                case "paleSet":return "领取白影套装";
                case "heyselInv":return "击退海泽尔";
                case "tongue":return "向罗莎莉亚献舌";
                case "heysel":return "召唤海泽尔";
                case "healSigil":return "治愈黑暗印记";
                default:return n.Title.Replace(story.Story.Title+" · ","");
            }
        }
        CalendarBand BandFor(QuestState story,Road n)=>Bands(story).Single(b=>b.Keys.Contains(n.Id));
        void OpenNode(QuestState story,Road n,CalendarFocus focus=CalendarFocus.Inspect)
        {
            OpenBand(story,BandFor(story,n),n.Id+"@"+plan.First,focus);
        }
        string NodeInfo(QuestState story,Road node)
        {
            var life=NodeLife(story,node);
            return node.Title+"   ·   "+plan.Location(node)+"\n"+life.Text+
                (!FutureView(story) && plan.Passed(node.Id)?"\n"+plan.StatusOf(node.Id):"");
        }
        Button SummaryCell(QuestState story,Road next,string tone)
        {
            var text=WorkTitle(story);
            var summary=Cell(text+" · 当前步骤",Shade(tone,.11),tone);
            summary.BorderThickness=new Thickness(3,0,0,0);
            var header=new DockPanel{Margin=new Thickness(8,0,5,0),VerticalAlignment=VerticalAlignment.Center};
            var full=Cell(text+" · 支线全局",(Brush)Resources["PageDetail"],"#795E40");
            full.Width=38;full.Height=22;
            var title=Caption("全局","#F6C88A",12,true);title.HorizontalAlignment=HorizontalAlignment.Center;
            full.Content=title;full.ToolTip="按剧情顺序查看整条支线";
            full.Click+=(o,e)=>{e.Handled=true;EnterStory(story);};
            DockPanel.SetDock(full,Dock.Right);header.Children.Add(full);
            string count=story.FullChain.Count(n=>plan.Passed(n.Id))+"/"+story.FullChain.Length;
            var status=Caption(WorkCount(story),tone,12,true);
            if(Current!=null) status.ToolTip="整条支线的本轮记录   "+count+
                (story.RequiredSteps.Length==0?"":"\n必做   "+string.Join("、",story.RequiredSteps.Select(n=>ShortAction(story,n))));
            status.Margin=new Thickness(3,0,6,0);DockPanel.SetDock(status,Dock.Right);header.Children.Add(status);
            var reward=story.Active(next)?plan.ObjectiveItem(next):null;
            if(reward==null && !Scoped(story)) reward=BandFor(story,next).Icons.OrderBy(i=>plan.Has(i.Id)).FirstOrDefault();
            if(reward!=null && !narrowGuide)
                header.Children.Add(new ContentPresenter{Width=25,Height=25,Margin=new Thickness(0,0,5,0),
                    Content=reward,ToolTip=reward.Name,ContentTemplate=(DataTemplate)FindResource("Thumb")});
            string branch=story.Story.Id!="Q15"?"":plan.ShadeCombined?" · 同轮":story.FullChain.Any(n=>n.Id=="paleInv")?" · 敌对":" · 友好";
            header.Children.Add(Caption((story.Tracked?"★ ":"")+text+branch,"#FFF1DC",narrowGuide?13:15,true));
            summary.Content=header;
            summary.ToolTip=text+"   ·   "+NodeInfo(story,next)+(Current!=null && story.ThisRound?"\n查看本轮下一步":"");
            summary.Click+=(o,e)=>OpenNode(story,next);
            summaries[story]=summary;
            return summary;
        }

        string HoldSummary(QuestState s)
        {
            if(s.Queued) return "已排入"+RoundTitle(plan.AddedLap)+"，可在详情中取消追加";
            if(s.Missed) return "你已将这条支线延后，可在「本轮步骤」中撤销";
            if(s.Interrupted) return "本轮已记录向罗莎莉亚贡献发青舌头，请核对记录或留到下一周目";
            if(s.Story.Id=="Q03" && plan.Steps.Any(r=>r.Lap==plan.First && r.Key=="heysel"))
                return "本轮计划召唤海泽尔。想保留希里丝支线，先别向罗莎莉亚贡献发青舌头";
            return s.Conflict;
        }

        // One story, one horizontal lane. Keep its complete index in the frozen
        // rail so a trip across several regions never hides the sequence.
        Grid CalendarRow(QuestState story)
        {
            var local=DisplayChain(story).Where(n=>scale.Place(n)>=0).ToArray();
            var centers=scale.StoryCenters(local);
            // Three fixed lines per card. Movement of the shared strip never hides a deadline.
            double height=shortGuide?84:90;
            var next=LocalStep(story);
            string tone=PriorityColor(Priority(story,next));
            var row=new Grid{Height=height,ClipToBounds=true,Tag=story,Background=phaseGrid};
            var layer=new Canvas{RenderTransform=fireDrift};
            row.Children.Add(layer);
            AddEdgeLinks(row,story,local,centers,height);
            if(Current!=null && story.Spare)
            {
                // A plan choice is not a map deadline. Keep its reason in sight
                // even if every action in this story is outside the viewport.
                var notice=Cell(story.Story.Title+" · "+story.HoldGroup,Shade(tone,.11),tone);
                notice.RenderTransform=frozenRail;notice.Width=Math.Max(0,VisibleTrackWidth-14);notice.Height=21;
                edgeUpdates.Add(_=>notice.Width=Math.Max(0,VisibleTrackWidth-14));
                notice.HorizontalAlignment=HorizontalAlignment.Left;notice.VerticalAlignment=VerticalAlignment.Bottom;
                notice.Margin=new Thickness(RailSize+7,0,0,1);
                notice.BorderThickness=new Thickness(2,0,0,0);
                var message=Caption(HoldSummary(story)+"    ›",tone,13,true);
                message.Margin=new Thickness(8,0,0,0);
                notice.Content=message;
                notice.ToolTip=story.Queued||story.Missed?HoldSummary(story):story.Conflict;
                notice.Click+=(o,e)=>OpenNode(story,next);
                row.Children.Add(notice);
            }
            var summary=SummaryCell(story,next,tone);
            var index=new StackPanel{Orientation=Orientation.Horizontal,Margin=new Thickness(7,0,0,0)};
            var rail=new Border{Width=RailSize,Height=height-30,VerticalAlignment=VerticalAlignment.Bottom,
                HorizontalAlignment=HorizontalAlignment.Left,RenderTransform=frozenRail,Background=(Brush)Resources["PageRail"],
                BorderBrush=Ink.Brush(tone),BorderThickness=new Thickness(3,0,0,0),Child=index};
            row.Children.Add(rail);
            summary.Width=RailSize;summary.Height=30;
            summary.HorizontalAlignment=HorizontalAlignment.Left;summary.VerticalAlignment=VerticalAlignment.Top;
            summary.RenderTransform=frozenRail;row.Children.Add(summary);
            double tileHeight=height-27;
            if(local.Length>1)
                PlaceOnTrack(layer,new Border{Background=Shade(tone,.29),IsHitTestVisible=false},
                    centers.First(),3+tileHeight/2,centers.Last()-centers.First(),2);
            var lives=local.Select(n=>NodeLife(story,n)).ToArray();
            var limits=lives.Select(w=>w.Marker).ToArray();
            var Emphasize=DrawWindows(layer,story,local,centers,limits,height-22);
            var selected=selectedBand!=null && story.Story.Id==Position.Selection?SelectedNode(story):null;
            var point=new Border{Background=Ink.Brush("#442E1C"),BorderBrush=Ink.Brush("#FFC07B"),
                BorderThickness=new Thickness(1),Visibility=Visibility.Hidden,IsHitTestVisible=false};
            Panel.SetZIndex(point,20);
            PlaceOnTrack(layer,point,0,3,118,tileHeight);
            highlightSpan[story]=node=>{
                selected=node;
                Emphasize(node);
                int i=Array.IndexOf(local,node);
                double xFire=i<0?-1:scale.Pixels(scale.Locate(FocusFire(node),-1));
                bool moved=(calendarFocus==CalendarFocus.Fire || calendarFocus==CalendarFocus.AlternateFire) &&
                    i>=0 && centers.All(x=>Math.Abs(xFire-x)>=118);
                point.Visibility=VisibleIf(moved);
                if(!moved) return;
                Canvas.SetLeft(point,xFire-59);
                var at=Caption(Ordinal(story,node)+" · "+FocusFire(node),"#FFDC9C",12,true);
                at.HorizontalAlignment=HorizontalAlignment.Center;
                point.Child=at;
            };
            for(int i=0;i<local.Length;i++)
            {
                var n=local[i];
                int number=Ordinal(story,n);
                double center=centers[i];
                string color=PriorityColor(Priority(story,n));
                bool active=Current!=null && n==story.Next && (story.ThisRound||story.NeedsCheck),passed=plan.Passed(n.Id);
                string name=WorkTitle(story)+" · "+number+" "+n.Title;
                var limit=limits[i];
                string info=NodeInfo(story,n);
                var place=scale.Place(n);
                var tick=scale.At(place);
                var fire=scale.Groups[tick.Region][tick.Index];
                bool lit=n.AlternateFire=="" && plan.Progress.Lit(fire);
                var tile=Cell(name,Shade(color,active?.32:passed?.15:.21),color);
                tile.Tag=new[]{n};
                tile.BorderThickness=new Thickness(active?3:1,1,1,1);
                var body=new StackPanel{VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(5,0,3,0)};
                string mark=passed?(n.Id=="paleShop"&&plan.ShopSkipped?"免 ":plan.Inferred(n.Id)?"推 ":"✓ "):!story.Chain.Contains(n)?"? ":"";
                body.Children.Add(Caption(number+"  "+ShortAction(story,n),passed?"#ADDBC6":"#FFF3E6",13,true));
                string travel=n.Id=="tongue"?"↗ ":plan.Stage(n)!=n.Fire || scale.Returns(story.FullChain,n)?"↩ ":"";
                var where=Caption(mark+travel+n.FireHint,lit?"#FFB361":color,12,lit);
                body.Children.Add(where);
                var life=lives[i];
                string timeColor=passed?"#A5D1BA":life.Check?"#E4C4FF":limit.Kind==LimitKind.Hard?"#FFB59F":
                    n.Life.Post=="yes" && life.Card=="结局后可做"?"#9CD7C1":"#F5D49C";
                var when=Caption(life.Card,timeColor,12,true);
                when.Tag=life;
                body.Children.Add(when);
                tile.Content=body;
                System.Windows.Automation.AutomationProperties.SetHelpText(tile,life.Text);
                // Connect a timed action to its deadline or the next step.
                // Its actual lifetime continues along the shared strip below.
                var due=scale.Deadline(limit);
                double stop=due<0?center:scale.Pixels(due);
                double edge=stop+scale.LabelWidth(limit)/2;
                if(i+1<local.Length) edge=Math.Min(edge,centers[i+1]-63);
                if(!story.Spare && limit.Kind!=LimitKind.Branch && edge>center+61 && stop>center &&
                    (Current==null || !story.ThisRound || story.Active(n) || passed))
                {
                    var extension=Cell(name+" · 可安排区间",Shade(color,.15),Shade(color,.43).ToString());
                    extension.BorderThickness=new Thickness(0,1,1,1);
                    extension.Focusable=false;extension.ToolTip=info;
                    extension.Click+=(o,e)=>OpenNode(story,n);
                    extension.MouseEnter+=(o,e)=>{if(e.LeftButton==System.Windows.Input.MouseButtonState.Released) Emphasize(n);};
                    extension.MouseLeave+=(o,e)=>Emphasize(selected);
                    PlaceOnTrack(layer,extension,center+58,3,edge-center-58,tileHeight);
                }
                PlaceOnTrack(layer,tile,center-59,3,118,tileHeight);
                var key=Cell(name+" · 定位步骤",Shade(color,active?.3:.11),color);
                // Keep every index reachable, including ten-step trial branches.
                int gap=local.Length>8?1:narrowGuide?2:3;
                key.Height=shortGuide?24:26;
                key.Width=Math.Min(narrowGuide?21:28,Math.Floor((RailSize-11)/local.Length)-gap);
                key.Margin=new Thickness(0,0,gap,0);
                key.BorderThickness=new Thickness(active?1:0,active?1:0,active?1:0,passed?3:1);
                var numberText=Caption(number.ToString(),active?"#FFF3DA":color,key.Width<20?11:13,true);
                numberText.HorizontalAlignment=HorizontalAlignment.Center;
                key.Content=numberText;
                index.Children.Add(key);
                foreach(var cell in new[]{key,tile})
                {
                    cell.ToolTip=info+(lit?"\n该营火已点燃":"");
                    cell.MouseEnter+=(o,e)=>{if(e.LeftButton==System.Windows.Input.MouseButtonState.Released) Emphasize(n);};
                    cell.MouseLeave+=(o,e)=>Emphasize(selected);
                    stepCells[cell]=(BandFor(story,n),n.Id,cell.Background);
                }
                tile.Click+=(o,e)=>OpenNode(story,n);
                key.Click+=(o,e)=>Seek(scale.Units(center));
            }
            if(story.Story.Id=="Q15" && !story.FullChain.Any(n=>n.Id=="paleInv"))
            {
                var preview=Cell("预览白色影子敌对路线",Brushes.Transparent,"#AF8C61");
                preview.Content=Caption(narrowGuide?"敌对 8 步 ›":"预览敌对路线 · 8 步  ›","#E7C399",12,true);
                preview.ToolTip="仅查看另一分支，不更改本轮规划";
                preview.BorderThickness=new Thickness(0);
                preview.Margin=new Thickness(6,0,0,0);
                preview.Click+=(o,e)=>EnterStory(story,true);
                index.Children.Add(preview);
            }
            highlightSpan[story](selected);
            return row;
        }

        // Keep the nearest offscreen steps reachable through gaps in a long story.
        // Cues only occupy empty space and never move the actual nodes.
        void AddEdgeLinks(Grid row,QuestState story,Road[] local,double[] centers,double height)
        {
            // A delayed scroll notification can arrive as the character changes.
            // Navigation uses the rendered row's data, never a newer plan.
            var labels=local.Select(n=>(title:Ordinal(story,n)+"  "+ShortAction(story,n),
                color:PriorityColor(Priority(story,n)),info:NodeInfo(story,n))).ToArray();
            foreach(bool back in new[]{true,false})
            {
                var cue=Cell(story.Story.Title+(back?" · 向前定位":" · 向后定位"),(Brush)Resources["PageDetail"],"#584C3A");
                cue.Height=28;cue.VerticalAlignment=VerticalAlignment.Top;
                cue.HorizontalAlignment=HorizontalAlignment.Left;cue.RenderTransform=frozenRail;
                cue.Visibility=Visibility.Hidden;
                int target=-1;
                cue.Click+=(o,e)=>{if(target>=0) Seek(scale.Units(centers[target]));};
                row.Children.Add(cue);
                void Update(double left)
                {
                    double width=VisibleTrackWidth;
                    double right=left+width;
                    double size=Math.Min(184,Math.Max(0,width/2-15));
                    cue.Width=size;
                    cue.Margin=new Thickness(RailSize+(back?8:width-size-8),(height-49)/2,0,0);
                    int slot=width<330?-1:back?Array.FindLastIndex(centers,c=>c<left-59):Array.FindIndex(centers,c=>c>right+59);
                    int adjacent=slot+(back?1:-1);
                    if(slot>=0 && adjacent>=0 && adjacent<local.Length &&
                        (back?centers[adjacent]-left:right-centers[adjacent])<size+74) slot=-1;
                    if(slot==target) return;
                    target=slot;
                    cue.Visibility=slot<0?Visibility.Hidden:Visibility.Visible;
                    if(slot<0) return;
                    var title=Caption((back?"‹  ":"")+labels[slot].title+(back?"":"  ›"),labels[slot].color,12,true);
                    title.HorizontalAlignment=HorizontalAlignment.Center;
                    cue.Content=title;cue.ToolTip=labels[slot].info;
                }
                edgeUpdates.Add(Update);
                Update(GuideScroll.HorizontalOffset-lead);
            }
        }

        static void PlaceOnTrack(Canvas layer,FrameworkElement element,double x,double y,double width,double height)
        {
            element.Width=width;element.Height=height;
            Canvas.SetLeft(element,x);Canvas.SetTop(element,y);
            layer.Children.Add(element);
        }

        // A window has one text-free range. Only the event owns a caption.
        // A shared deadline keeps all matching step numbers when a card is
        // selected or hovered. Different suggestions can still be inspected.
        Action<Road> DrawWindows(Canvas layer,QuestState story,Road[] local,double[] centers,QuestLimit[] limits,double top)
        {
            if(Current!=null && story.Spare) return _=>{};
            var ranges=new List<(Road node,Button line,int rank)>();
            var markers=new List<Action<Road>>();
            var badges=new List<(Button pin,double stop,double start,Action jump)>();
            var ends=limits.Select(scale.Deadline).ToArray();
            var timed=Enumerable.Range(0,local.Length).Where(i=>ends[i]>=0).ToArray();
            bool Passed(int i)=>plan.Passed(local[i].Id);
            bool Planned(int i)=>Current==null || story.Active(local[i]) || story.Check==local[i];
            bool Show(int i)=>!story.ThisRound || Planned(i) || Passed(i);
            int PriorityOf(int i)=>(Passed(i)?0:Planned(i)?8:4)+
                (limits[i].Kind==LimitKind.Hard?3:limits[i].Kind==LimitKind.Branch?2:1);
            foreach(int i in timed)
            {
                var node=local[i];
                var limit=limits[i];
                double first=centers[i],stop=scale.Pixels(ends[i]);
                if(first>=stop || limit.Kind==LimitKind.Branch || !Show(i)) continue;
                string color=PriorityColor(Priority(story,node));
                var line=Cell(story.Story.Title+" · "+node.Title+" · "+limit.Label,Shade(color,.16),color);
                line.BorderThickness=new Thickness(2,0,0,1);
                line.Tag=node;line.ToolTip=NodeInfo(story,node);
                line.Click+=(o,e)=>OpenNode(story,node);
                PlaceOnTrack(layer,line,first-59,top,stop-first+59+scale.LabelWidth(limit)/2,19);
                ranges.Add((node,line,PriorityOf(i)));
            }
            foreach(var endpoint in timed.GroupBy(i=>ends[i]).OrderBy(g=>g.Key))
            {
                var group=endpoint.OrderByDescending(PriorityOf).ThenByDescending(i=>i).ToArray();
                int primary=group[0],shown=-1;
                bool single=false;
                double stop=scale.Pixels(endpoint.Key);
                var pin=Cell("",Brushes.Transparent,"#D9BD8B");
                Panel.SetZIndex(pin,30);
                void Jump()=>OpenNode(story,local[shown],CalendarFocus.Deadline);
                pin.Click+=(o,e)=>Jump();
                double width=scale.LabelWidth(limits[primary]);
                PlaceOnTrack(layer,pin,stop-width/2,top,width,19);
                double start=group.Where(i=>!Passed(i) && Show(i) && limits[i].Kind!=LimitKind.Branch)
                    .Select(i=>centers[i]-59).DefaultIfEmpty(stop).Min();
                badges.Add((pin,stop,start,Jump));
                markers.Add(focus=>{
                    int index=Array.FindIndex(group,i=>local[i]==focus);
                    int choice=index<0?primary:group[index];
                    pin.Visibility=VisibleIf(index>=0 || Show(choice));
                    if(shown==choice && single==(index>=0)) return;
                    shown=choice;single=index>=0;
                    var due=limits[choice];
                    string color=Passed(choice) || !Planned(choice)?PriorityColor(Priority(story,local[choice])):ToneFor(due);
                    var peers=group.Where(i=>(!single || due.Kind==LimitKind.Hard || i==choice) &&
                        limits[i].Event==due.Event && limits[i].Label==due.Label && Passed(i)==Passed(choice) &&
                        Planned(i)==Planned(choice)).OrderBy(i=>i);
                    string numbers=string.Join("·",peers.Select(i=>Ordinal(story,local[i])));
                    bool reverse=centers[choice]>stop+1 && due.Kind!=LimitKind.Branch;
                    var label=Caption(numbers+(reverse?" ↩ ":"  ")+due.Label,color,12,true);
                    label.Tag=numbers+"  "+NodeLife(story,local[choice]).Card.Replace("最晚·","");
                    label.Measure(new Size(double.PositiveInfinity,double.PositiveInfinity));
                    label.HorizontalAlignment=HorizontalAlignment.Center;
                    pin.Background=Shade(color,.16);
                    pin.BorderBrush=Ink.Brush(color);
                    pin.BorderThickness=new Thickness(1,0,1,due.Kind==LimitKind.Hard?2:1);
                    pin.Content=label;
                    pin.Tag=due;
                    System.Windows.Automation.AutomationProperties.SetName(pin,story.Story.Title+" · "+due.Label);
                    pin.ToolTip=string.Join("\n",group.Where(i=>Show(i)||i==choice).OrderBy(i=>i)
                        .Select(i=>Ordinal(story,local[i])+"  "+ShortAction(story,local[i])+"   ·   "+(Passed(i)?plan.StatusOf(local[i].Id):limits[i].Label)));
                });
            }
            // Keep a long window legible while its endpoint is beyond the
            // viewport. One directional link may occupy empty space on the line.
            // The actual tick never moves, and the hint yields before it appears.
            if(badges.Count==0) return _=>{};
            var hint=Cell(story.Story.Title+" · 前往屏幕外的截止点",Brushes.Transparent,"#846345");
            hint.Visibility=Visibility.Hidden;
            hint.Focusable=false;hint.BorderThickness=new Thickness(0);
            var hintText=Caption("","#FFE0B4",12,true);
            hint.Content=hintText;
            Panel.SetZIndex(hint,31);
            PlaceOnTrack(layer,hint,0,top,0,19);
            Action go=null;
            hint.Click+=(o,e)=>go?.Invoke();
            // Keep one legible link inside the uncovered track, never a fragment
            // of a second caption behind the fixed rail or the details pane.
            bool FitHint(string title,double room)
            {
                if(hintText.Text!=title)
                {
                    hintText.Text=title;
                    hintText.Measure(new Size(double.PositiveInfinity,double.PositiveInfinity));
                    hint.Width=Math.Ceiling(hintText.DesiredSize.Width)+12;
                }
                return hint.Width<=room;
            }
            void UpdateHint(double left)
            {
                double right=left+VisibleTrackWidth;
                double free=left+4;
                go=null;
                foreach(var badge in badges)
                {
                    if(badge.pin.Visibility!=Visibility.Visible) continue;
                    var caption=(TextBlock)badge.pin.Content;
                    double half=caption.DesiredSize.Width/2+3;
                    bool fits=badge.stop-half>=left && badge.stop+half<=right;
                    caption.Opacity=fits?1:0;
                    double begin=badge.stop-badge.pin.Width/2,end=badge.stop+badge.pin.Width/2;
                    if(fits)
                    {
                        free=Math.Max(free,end+5);
                        continue;
                    }
                    bool inView=badge.stop>=left && badge.stop<=right;
                    double x=Math.Max(free,(inView?begin:badge.start)+4);
                    double room=Math.Min(right,inView?end:begin)-4-x;
                    if(go!=null || badge.stop<left || room<54) continue;
                    if((inView || !FitHint(caption.Text+"  →",room)) &&
                        !FitHint((string)caption.Tag+(inView?"":"  →"),room)) continue;
                    hint.Background=badge.pin.Background;
                    hintText.Foreground=caption.Foreground;
                    hint.ToolTip=badge.pin.ToolTip;
                    go=badge.jump;
                    Canvas.SetLeft(hint,x);
                }
                hint.Visibility=go==null?Visibility.Hidden:Visibility.Visible;
            }
            edgeUpdates.Add(UpdateHint);
            return focus=>{
                foreach(var span in ranges)
                {
                    bool hot=span.node==focus;
                    Panel.SetZIndex(span.line,hot?20:span.rank);
                    span.line.Opacity=focus==null || hot?1:.16;
                    span.line.IsHitTestVisible=focus==null || hot;
                }
                foreach(var update in markers) update(focus);
                UpdateHint(GuideScroll.HorizontalOffset-lead);
            };
        }
    }
}
