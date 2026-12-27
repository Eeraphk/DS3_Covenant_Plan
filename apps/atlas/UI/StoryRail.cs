using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace EmberAtlas
{
    public partial class AtlasWindow
    {
        double cardWidth=302;
        void FitStory()
        {
            if(FullStory==null) return;
            bool compact=ActualHeight<665;
            Grid.SetRow(FullStory,compact?0:2);
            Grid.SetRowSpan(FullStory,compact?3:1);
        }
        void FitStoryCards(object sender,SizeChangedEventArgs e)
        {
            double width=e.NewSize.Width-20;
            if(width<=0 || !e.WidthChanged) return;
            double first=StoryRail.HorizontalOffset/cardWidth;
            cardWidth=Math.Floor(width/Math.Max(1,Math.Floor(width/280)));
            foreach(FrameworkElement card in StoryCards.Children) card.Width=cardWidth;
            StoryRail.ScrollToHorizontalOffset(first*cardWidth);
        }
        int currentCard;
        void ViewStory(object sender,RoutedEventArgs e)
        {
            if(Picked?.Story!=null) EnterStory(Picked.Story);
        }
        void EnterStory(QuestState story,bool previewHostile=false)
        {
            StoryCards.Children.Clear();
            if(previewHostile)
            {
                // A separate read-only view. Never replace a friendly plan or its progress.
                story=new QuestState{Story=story.Story,FullChain=story.Story.Chain.Select(k=>itinerary.Roads[k]).ToArray(),
                    Chain=Array.Empty<Road>()};
            }
            var chain=story.FullChain;
            currentCard=previewHostile?0:story.Complete?chain.Length-1:Array.IndexOf(chain,story.Next);
            StoryTitle.Text=previewHostile?"白色影子 · 敌对路线预览  /  "+chain.Length+" 步":story.Story.Title+"   /   "+(Current==null?chain.Length+" 步":
                "已完成 "+chain.Count(r=>plan.Passed(r.Id))+" / "+chain.Length);
            StoryTitle.ToolTip=StoryTitle.Text+"   ·   滚轮或左右键浏览";
            StoryCurrent.Content=previewHostile?"回到开头":story.Complete?"查看结尾":Current==null?"回到开头":"定位当前";
            for(int i=0;i<chain.Length;i++) StoryCards.Children.Add(StoryCard(story,i,previewHostile));
            FitStory();
            FullStory.Visibility=Visibility.Visible;
            FullStory.UpdateLayout();
            StoryBack.Focus();
            FocusCard(currentCard);
        }
        void ExitStory(object sender,RoutedEventArgs e)
        {
            FullStory.Visibility=Visibility.Collapsed;
            if(OpenStory.IsVisible) OpenStory.Focus();
            else GuideScroll.Focus();
        }
        void FocusCard(int index)
        {
            int slots=Math.Max(1,(int)((StoryRail.ViewportWidth-20)/cardWidth));
            StoryRail.ScrollToHorizontalOffset(Math.Max(0,index-slots/2)*cardWidth);
        }
        void ScrollStory(object sender,RoutedEventArgs e)
        {
            if(sender==StoryCurrent) FocusCard(currentCard);
            else StoryRail.ScrollToHorizontalOffset(StoryRail.HorizontalOffset+(sender==StoryRight?cardWidth:-cardWidth));
        }
        double dragStart,dragOffset;
        void StartRailDrag(object sender,MouseButtonEventArgs e)
        {
            if(e.StylusDevice!=null || StoryRail.ScrollableWidth<=0) return;
            dragStart=e.GetPosition(StoryRail).X;
            dragOffset=StoryRail.HorizontalOffset;
            StoryCards.CaptureMouse();
        }
        void DragRail(object sender,MouseEventArgs e)
        {
            if(!StoryCards.IsMouseCaptured) return;
            if(e.LeftButton!=MouseButtonState.Pressed) { StoryCards.ReleaseMouseCapture();return; }
            StoryRail.ScrollToHorizontalOffset(dragOffset+dragStart-e.GetPosition(StoryRail).X);
        }
        void ReleaseRail(object sender,MouseButtonEventArgs e)
        {
            if(StoryCards.IsMouseCaptured) StoryCards.ReleaseMouseCapture();
        }
        void RollStory(object sender,MouseWheelEventArgs e)
        {
            // Keep long instructions readable in the minimum window.
            for(var source=e.OriginalSource as Visual;source!=null && source!=StoryRail;
                source=VisualTreeHelper.GetParent(source) as Visual)
                if(source is ScrollViewer inner && (e.Delta<0?inner.VerticalOffset<inner.ScrollableHeight:inner.VerticalOffset>0))
                    return;
            StoryRail.ScrollToHorizontalOffset(StoryRail.HorizontalOffset-e.Delta*1.65);
            e.Handled=true;
        }
        void CheckStoryEdges(object sender,ScrollChangedEventArgs e)
        {
            if(e.OriginalSource!=StoryRail) return;
            StoryLeft.IsEnabled=e.HorizontalOffset>0;
            StoryRight.IsEnabled=e.HorizontalOffset+.5<StoryRail.ScrollableWidth;
        }
        void StoryKeys(KeyEventArgs e)
        {
            if(e.Key==Key.Escape) ExitStory(null,null);
            else if(e.Key==Key.Left || e.Key==Key.Right) ScrollStory(e.Key==Key.Left?StoryLeft:StoryRight,null);
            else if(e.Key==Key.Home) StoryRail.ScrollToLeftEnd();
            else if(e.Key==Key.End) StoryRail.ScrollToRightEnd();
            else return;
            e.Handled=true;
        }
        FrameworkElement StoryCard(QuestState story,int index,bool preview)
        {
            var node=story.FullChain[index];
            bool done=!preview && Current!=null && plan.Passed(node.Id);
            bool now=Current!=null && node==story.Next && (story.ThisRound || story.NeedsCheck);
            bool delayed=hero.Deferred.Contains(node.Id);
            var bar=story.Chain.Contains(node)?Bands(story).Single(b=>b.Keys.Contains(node.Id)):null;
            var scheduled=bar==null?null:assignments[bar].FirstOrDefault(s=>s.Key==node.Id);
            string status=preview||Current==null?"路线预览":node.Id=="paleShop"&&plan.ShopSkipped?"无需补买":done?plan.Inferred(node.Id)?"推断":"✓ 已完成":delayed?"已延后":now?
                (story.PendingCheck(node)?story.Status:"当前步骤"):story.PendingCheck(node)?"待核对":story.Spare||story.Settled?story.Status:bar==null?"前置未核实":!story.Active(node)?"未排入本轮":"后续步骤";
            string gold=done?"#96D9BF":now?"#FFB46E":"#D7BD92";
            string edge=done?"#457C6C":now?"#EE944E":"#5B5043";
            var card=new DockPanel{Width=cardWidth,Background=(Brush)Resources["PageList"]};
            var header=new DockPanel{Height=39,Margin=new Thickness(7,0,7,0)};
            var ordinal=Caption((index+1).ToString("00"),gold,21,true);
            ordinal.Margin=new Thickness(8,0,10,0);header.Children.Add(ordinal);
            var region=Caption(JourneyStage.Region(plan.Stage(node)),gold,16,true);
            header.Children.Add(region);
            DockPanel.SetDock(header,Dock.Top);card.Children.Add(header);
            var axis=new Grid{Height=22};
            axis.Children.Add(new Border{Height=2,Background=Ink.Brush(edge)});
            axis.Children.Add(new Border{Width=11,Height=11,Background=Ink.Brush(gold),
                HorizontalAlignment=HorizontalAlignment.Left,Margin=new Thickness(22,0,0,0),
                RenderTransformOrigin=new Point(.5,.5),RenderTransform=new RotateTransform(45)});
            DockPanel.SetDock(axis,Dock.Top);card.Children.Add(axis);
            var pane=new DockPanel();
            var frame=new Border{Margin=new Thickness(6,5,6,0),Padding=new Thickness(14,12,14,9),Child=pane,
                Background=done?Ink.Brush("#172621"):(Brush)Resources[now?"PageSelected":"PageDetail"],
                BorderBrush=Ink.Brush(edge),BorderThickness=new Thickness(1)};
            card.Children.Add(frame);
            var statusLine=new DockPanel{Margin=new Thickness(0,0,0,8)};
            string kind=Current==null||scheduled==null?"":scheduled.Optional?"可选":"必做";
            var tag=Caption(kind,PriorityColor(kind),13,kind=="必做");
            DockPanel.SetDock(tag,Dock.Right);statusLine.Children.Add(tag);
            statusLine.Children.Add(Caption(status,done?PriorityColor("已完成"):now&&!story.PendingCheck(node)?gold:PriorityColor(status),14,true));
            DockPanel.SetDock(statusLine,Dock.Top);pane.Children.Add(statusLine);
            var detail=ActionLink("查看这一步  →",now);
            detail.Visibility=VisibleIf(bar!=null);
            detail.Click+=(o,e)=>{
                FullStory.Visibility=Visibility.Collapsed;
                OpenBand(story,bar,node.Id+"@"+plan.First);
            };
            DockPanel.SetDock(detail,Dock.Bottom);pane.Children.Add(detail);
            var body=new StackPanel();
            void Paragraph(string value,string color,double size,bool bold=false)
            {
                if(string.IsNullOrWhiteSpace(value)) return;
                var t=Caption(value,color,size,bold);
                t.TextTrimming=TextTrimming.None;t.TextWrapping=TextWrapping.Wrap;
                t.LineHeight=size*1.55;t.Margin=new Thickness(0,0,0,7);
                body.Children.Add(t);
            }
            Paragraph(node.Title.Replace(story.Story.Title+" · ",""),"#F6E4C6",17,true);
            var life=NodeLife(story,node);
            var limit=life.Marker;
            Paragraph(plan.Location(node),gold,14,true);
            Paragraph(life.Due,"#FFBC85",14,true);
            Paragraph(life.Start,"#E9DECA",13);
            Paragraph(life.After,node.Life.Post=="no"?"#FFB39F":"#EBD19F",13);
            Paragraph(life.Recovery,"#CDC1B3",13);
            Paragraph(preview?node.Body:done?plan.StatusOf(node.Id):story.Check==node?
                (node.Id=="heysel"?"先核对动作栏的「郑重道谢」。":"本轮在"+limit.Name+"前做过这一步吗？"):plan.ActionText(node),"#E4DDD3",14);
            if(story.PendingCheck(node)) Paragraph(story.ReviewNotes[node],"#FFB481",13);
            else if(now) Paragraph(story.Hint!=""?story.Hint:story.Conflict,"#FFB481",13);
            if(!preview && !plan.Passed(node.Id) && !story.Spare && story.Check!=node) Paragraph(plan.BeforeAction(node),"#E4DDD3",13);
            string risk=preview || Current==null?node.Warning:done?"":plan.ImmediateRisk(node);
            if(!done && risk!="" && risk!=story.Hint) Paragraph(risk,"#FFB481",13);
            pane.Children.Add(new ScrollViewer{Content=body,HorizontalScrollBarVisibility=ScrollBarVisibility.Disabled,
                VerticalScrollBarVisibility=ScrollBarVisibility.Auto});
            return card;
        }
    }
}
