using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;

namespace EmberAtlas
{
    public partial class AtlasWindow
    {
        // The list is shared by the story and the journey stop. Keep stable
        // link keys even when two different payments yield the same material.
        void NestList(int number)
        {
            Timeline.Visibility=Visibility.Visible;
            var call=catalog.ById[NestTrade.Call];
            bool learned=plan.Has(call.Id);
            var goals=plan.NestGoals(number).ToDictionary(s=>s.Item.Id);
            int total=itinerary.NestRewards.Count+1;
            int count=itinerary.NestRewards.Keys.Count(plan.Has)+(learned?1:0);
            var main=SectionPane(Timeline,"rewards","交换清单    已收集 "+count+" / "+total);
            var gesture=ActionLink((learned?"✓  ":"◇  ")+call.Name,!learned);
            BindDeskItem(gesture,call,"reward/"+call.Id);
            main.Children.Add(gesture);
            void Hint(Panel panel,string text,string color="#C9BEAC")
            {
                panel.Children.Add(new TextBlock{Text=text,TextWrapping=TextWrapping.Wrap,FontSize=13,
                    Foreground=Ink.Brush(color),Margin=new Thickness(2,0,1,5)});
            }
            if(!learned) Hint(main,"首次换下方带「呼叫」的任意一项，就能学会这个动作。");
            Hint(main,"放下 1 件   →   拾取奖励。点物品名可查出处。");
            void Trade(Panel panel,NestTrade t)
            {
                var held=plan.NestMaterial(t,number);
                var input=held??t.Inputs[0];
                bool have=t.Collectible && plan.Has(t.Reward.Id);
                var pair=new Grid();
                pair.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(45,GridUnitType.Star)});
                pair.ColumnDefinitions.Add(new ColumnDefinition{Width=GridLength.Auto});
                pair.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(55,GridUnitType.Star)});
                var cost=ActionLink(t.Chime?"未强化"+input.Name:t.Cost);
                cost.ToolTip=t.Source;
                BindDeskItem(cost,input,"cost/"+t.Inputs[0].Id);
                pair.Children.Add(cost);
                var arrow=new TextBlock{Text="→",VerticalAlignment=VerticalAlignment.Center,
                    Foreground=Ink.Brush("#C9BEAC"),Margin=new Thickness(2,0,7,0)};
                Grid.SetColumn(arrow,1);pair.Children.Add(arrow);
                var reward=ActionLink((t.Collectible?have?"✓  ":"◇  ":"")+t.Result,!have);
                if(have) reward.Foreground=Ink.Brush("#A5D1BA");
                BindDeskItem(reward,t.Reward,"result/"+t.Inputs[0].Id);
                Grid.SetColumn(reward,2);pair.Children.Add(reward);
                var row=new StackPanel();
                row.Children.Add(pair);
                var stock=plan.NestStock(t,number);
                string status=string.Join("  ·  ",new[]{
                    goals.ContainsKey(t.Reward.Id)?number==plan.First?"本轮目标":RoundTitle(number):"",
                    stock=="需准备"?"":stock,
                    !learned && t.Bonus?"附送「呼叫」":""}.Where(x=>x!=""));
                if(status!="") Hint(row,status);
                if(!have && t.Caution!="") Hint(row,t.Caution,"#EAC08D");
                panel.Children.Add(new Border{BorderBrush=Ink.Brush("#39342E"),BorderThickness=new Thickness(0,1,0,0),
                    Padding=new Thickness(0,2,0,2),Child=row});
            }
            foreach(var t in itinerary.Nest.Where(t=>t.Collectible)
                .OrderBy(t=>goals.TryGetValue(t.Reward.Id,out var s)?s.Order:int.MaxValue).ThenBy(t=>plan.Has(t.Reward.Id)))
                Trade(main,t);
            var other=SectionPane(Timeline,"otherTrades","其他交换    仅供参考");
            Hint(other,"同一种奖励每轮只换一次。多种材料能换同一奖励时，选一种即可。");
            foreach(var t in itinerary.Nest.Where(t=>!t.Collectible)) Trade(other,t);
        }
    }
}
