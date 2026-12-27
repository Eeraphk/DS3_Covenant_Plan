using System;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Automation;

namespace EmberAtlas
{
    public partial class AtlasWindow
    {
        QuestGuide suggestion;
        string flameKey;
        sealed class GuideOrigin
        {
            public string Edition,Query;
            public int Stage,Scope;
            public double X,Y;
        }
        GuideOrigin guideReturn;
        void RefreshGuide()
        {
            suggestion=plan.NextQuest();
            var g=suggestion;
            bool hot=g!=null && g.Rank<2;
            string tone=g==null?"#ACA9B2":g.Verify?"#D4B3FF":hot?"#FF9782":"#FFD08B";
            NextGuide.Background=g==null?(Brush)Resources["PageDetail"]:Shade(tone,.17);
            NextGuide.BorderBrush=NextGuide.Foreground=Ink.Brush(tone);
            NextGuide.IsEnabled=g!=null;
            GuideDot.Visibility=VisibleIf(g==null || g.Verify);
            Ember.Visibility=VisibleIf(g!=null && !g.Verify);
            OuterFire.Fill=Ink.Brush(hot?"#FF6340":"#FFA134");
            string key=null;
            if(g==null)
            {
                GuideLabel.Text="下一步";
                GuideAction.Text=Current==null?"检测后查看下一步":plan.EmptyTracking?"暂无追踪目标":"暂无支线待办";
                NextGuide.ToolTip=null;
            }
            else
            {
                var q=g.Story;
                var n=g.Node;
                string title=q.TitleFor(q.Required?q.RequiredSteps:q.Focus);
                string action=g.Before?.Title??ShortAction(q,n);
                string fire=g.Before?.Where??n.FireHint;
                string reason=g.Verify?"待核对":g.Before!=null?"先做前置":g.Rank==0?"限时必做":g.Rank==1?"限时可选":"按本轮规划";
                GuideLabel.Text=(g.Verify?"先核对":g.Before!=null?"先做前置":"下一步")+" · "+title;
                GuideAction.FontSize=narrowGuide?12:13;
                GuideAction.Text=action+" · "+fire;
                if(action.Length+fire.Length>(narrowGuide?11:15))
                {
                    GuideLabel.Text+=" · "+fire;
                    GuideAction.Text=action;
                }
                NextGuide.ToolTip=reason+" · "+EditionOf(q,n)+" · "+title+"\n"+action+" · "+fire+"\n"+plan.Life(q,n).Due+
                    (q.ReviewNotes.TryGetValue(n,out var note)?"\n"+note:"")+"\n点击查看任务";
                if(!g.Verify) key=Current.Index+"@"+plan.First+"/"+q.Story.Id+"/"+n.Id+"/"+g.Before?.Key;
            }
            AutomationProperties.SetName(NextGuide,GuideLabel.Text+" "+GuideAction.Text);
            if(key==flameKey) return;
            bool burst=key!=null && flameKey!=null;
            flameKey=key;
            AnimateEmber(burst);
        }

        void GuideVisibility(object sender,DependencyPropertyChangedEventArgs e)=>AnimateEmber(false);
        void AnimateEmber(bool burst)
        {
            if(Beat==null || Rise==null) return;
            Beat.BeginAnimation(ScaleTransform.ScaleYProperty,null);
            Sparks.BeginAnimation(OpacityProperty,null);
            Rise.BeginAnimation(TranslateTransform.YProperty,null);
            if(flameKey==null || !NextGuide.IsVisible || !SystemParameters.ClientAreaAnimation) return;
            var pulse=new DoubleAnimationUsingKeyFrames{Duration=TimeSpan.FromSeconds(2),RepeatBehavior=RepeatBehavior.Forever};
            void Frame(double time,double value)=>pulse.KeyFrames.Add(new SplineDoubleKeyFrame(value,
                KeyTime.FromTimeSpan(TimeSpan.FromSeconds(time)),new KeySpline(.32,0,.3,1)));
            Frame(0,1);Frame(.17,1.11);Frame(.35,.97);Frame(.53,1.07);Frame(.93,.96);Frame(2,1);
            Beat.BeginAnimation(ScaleTransform.ScaleYProperty,pulse);
            if(!burst) return;
            var half=TimeSpan.FromMilliseconds(280);
            Beat.BeginAnimation(ScaleTransform.ScaleYProperty,new DoubleAnimation(1,1.38,half){
                AutoReverse=true,FillBehavior=FillBehavior.Stop},HandoffBehavior.Compose);
            Sparks.BeginAnimation(OpacityProperty,new DoubleAnimation(0,1,half){AutoReverse=true,FillBehavior=FillBehavior.Stop});
            Rise.BeginAnimation(TranslateTransform.YProperty,new DoubleAnimation(0,-16,TimeSpan.FromMilliseconds(560)){FillBehavior=FillBehavior.Stop});
        }

        void FollowGuide(object sender,RoutedEventArgs e)
        {
            var g=suggestion;
            if(g==null) return;
            if(guideReturn==null) guideReturn=new GuideOrigin{Edition=edition,Query=GuideSearch.Text,
                Scope=GuideScope.SelectedIndex,Stage=stage,X=location,Y=GuideScroll.VerticalOffset};
            changingGuide=true;
            edition=EditionOf(g.Story,g.Node);
            stage=-1;GuideSearch.Clear();GuideScope.SelectedIndex=0;
            changingGuide=false;
            selectedBand=null;
            OpenNode(g.Story,g.Node,CalendarFocus.Card);
        }
        void RestoreGuide()
        {
            var saved=guideReturn;
            guideReturn=null;
            changingGuide=true;
            edition=saved.Edition;stage=saved.Stage;GuideScope.SelectedIndex=saved.Scope;GuideSearch.Text=saved.Query;
            changingGuide=false;
            RenderCalendar();
            GuideScroll.ScrollToHorizontalOffset(scale.Pixels(saved.X));
            GuideScroll.ScrollToVerticalOffset(saved.Y);
            GuideScroll.Focus();
        }

        void GuidePrerequisite(QuestState story,Road node)
        {
            var g=suggestion;
            if(guideReturn==null || g?.Story!=story || g.Node!=node || g.Before==null) return;
            var first=g.Before;
            Say(Condition,(g.Verify?"先核对":"先完成")+" · "+first.Title+" · "+first.Where);
            var link=ActionLink("查看前置步骤 →",true);
            link.Click+=(sender,e)=>{
                trail.Push(positions[1]);
                positions[1]=new Bookmark{Section=first.Lap.ToString(),Selection=first.Identifier,RevealTransit=true};
                Navigate(1);
            };
            LinkedActions.Children.Add(link);
        }
    }
}
