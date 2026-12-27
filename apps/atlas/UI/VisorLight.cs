using System;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Animation;

namespace EmberAtlas
{
    // All coordinates are in the verified 1920 × 620 artwork. Reuse the
    // banner transform, including its crop on narrow displays.
    internal static class VisorLight
    {
        static readonly Point Far=new Point(1215,116);
        static readonly Point Near=new Point(1263,117);
        static Color C(string value)=>(Color)ColorConverter.ConvertFromString(value);
        static DrawingGroup Layer(Action<DrawingContext> paint)
        {
            var art=new DrawingGroup();
            using(var d=art.Open()) paint(d);
            art.Freeze();
            return art;
        }
        static void Shape(DrawingContext d,string color,string path)
            =>d.DrawGeometry(Ink.Brush(color),null,Geometry.Parse(path));
        static void Halo(DrawingContext d,double x,double y,double rx,double ry,string centre,string middle,string rim)
        {
            var brush=new RadialGradientBrush();
            brush.GradientStops.Add(new GradientStop(C(centre),0));
            brush.GradientStops.Add(new GradientStop(C(middle),.36));
            brush.GradientStops.Add(new GradientStop(C(rim),.72));
            brush.GradientStops.Add(new GradientStop(C("#00B30009"),1));
            d.DrawEllipse(brush,null,new Point(x,y),rx,ry);
        }
        static void Eye(DrawingContext d,Point p,bool near)
        {
            d.PushTransform(new MatrixTransform(near?1:-.74,0,0,near?1:.89,p.X,p.Y));
            d.PushTransform(new RotateTransform(-9));
            Halo(d,1,0,66,36,"#FFFF250B","#EFFF0010","#52FF0006");
            Halo(d,1,0,44,17,"#FFFFE69E","#FFFF3713","#B7FF0015");
            // Jagged reflected light on the lower visor, then the incandescent slit.
            Shape(d,"#C3FF290A","M-15,6 Q-8,11 9,8 L1,12 L-7,11 Z M12,8 L26,2 18,8 Z");
            Shape(d,"#FFF01908","M-21,-5 L-7,-6 19,-9 34,-11 15,0 6,6 -8,6 -15,2 Z");
            Shape(d,"#FFFFB15F","M-18,-3 L-6,-5 13,-5 23,-7 9,1 3,4 -9,4 Z");
            Shape(d,"#FFFFF7D6","M-13,-2 L-8,-3 13,-4 4,2 -6,3 Z");
            d.Pop();d.Pop();
        }
        static readonly Lazy<DrawingGroup> Base=new Lazy<DrawingGroup>(()=>Layer(d=>{
            Halo(d,1242,120,196,80,"#CB310008","#AB470105","#4B75110D");
            Halo(d,1240,115,127,56,"#F9D90002","#BBBF0200","#429A000D");
            Shape(d,"#D3280006","M1190,108 L1237,98 1289,111 1310,105 1280,131 1238,125 1201,131 Z");
            Halo(d,1238,117,185,21,"#FFFF230A","#D9FF0000","#33FD0000");
            Eye(d,Far,false);
            Eye(d,Near,true);
            // Keep the central ridge of the helmet intact.
            Shape(d,"#D7750C04","M1238,100 L1241,111 1240,119 1245,130 1238,125 1236,117 Z");
            Shape(d,"#F8FD4C20","M1240,107 L1242,117 1245,125 1240,121 Z");
            Shape(d,"#ACFF3110","M1292,116 L1306,105 1316,94 1312,104 Z M1190,112 L1205,120 1194,115 Z");
        }));
        static readonly Lazy<DrawingGroup> Plume=new Lazy<DrawingGroup>(()=>Layer(d=>{
            // Eddies taper into the wind. The darker edges keep the red visible on gold.
            Shape(d,"#9BC50802","M1258,120 C1294,94 1315,122 1353,88 Q1348,96 1341,100 C1376,84 1386,94 1420,62 Q1398,90 1378,96 Q1392,95 1417,82 Q1394,99 1358,100 C1334,110 1317,124 1258,120 Z");
            Shape(d,"#BBE50808","M1281,113 C1323,103 1311,86 1363,82 Q1341,85 1330,98 Q1351,82 1378,86 Q1357,86 1336,104 Q1311,117 1281,118 Z");
            Shape(d,"#EEFF2A03","M1268,116 C1304,97 1326,117 1361,93 Q1319,122 1268,116 Z");
            Shape(d,"#E3FF8F33","M1274,116 Q1289,109 1314,111 L1336,105 Q1328,112 1274,116 Z");
            Shape(d,"#9EC00002","M1218,119 C1173,114 1184,93 1142,92 Q1156,95 1163,105 C1137,94 1128,101 1100,80 Q1112,97 1144,105 Q1127,105 1108,100 Q1153,115 1218,119 Z");
            Shape(d,"#DFFF2403","M1211,117 Q1183,115 1162,98 Q1178,112 1191,114 L1168,111 Z");
            Shape(d,"#ABCC1305","M1332,78 Q1368,63 1380,46 Q1377,60 1356,69 Z M1136,86 L1110,71 1121,81 Z");
        }));
        static readonly Lazy<DrawingGroup> Blaze=new Lazy<DrawingGroup>(()=>Layer(d=>{
            d.PushTransform(new RotateTransform(-1.3,1240,117));
            Halo(d,1241,117,325,10,"#FFFFE8A3","#FAFF1907","#85FA1404");
            Shape(d,"#F5EE1004","M879,117 L1152,115 1239,114 1338,115 1582,117 1319,119 1227,120 1073,118 Z");
            Shape(d,"#FFFEA446","M991,117 L1218,115.5 1269,115 1475,117 1265,118 1187,117.7 Z");
            Shape(d,"#FFFFFBE2","M1119,117 L1213,115.9 1273,116 1402,117 1261,117.6 Z");
            Shape(d,"#BFFE1700","M976,121 L1185,119 1095,121 Z M1284,112 L1516,108 1359,113 Z");
            d.Pop();
            foreach(Point p in new[]{Far,Near})
            {
                d.PushTransform(new RotateTransform(16,p.X,p.Y));
                Halo(d,p.X,p.Y,4.3,p==Near?60:37,"#FFFFEFC1","#EBFF6C27","#70FF1202");
                d.Pop();
                Halo(d,p.X,p.Y,12,7,"#FFFFFFFF","#FFFFF7D4","#E9FF9A45");
            }
        }));
        static DrawingGroup Sparks(int seed)
        {
            return Layer(d=>{
                var random=new Random(seed);
                var bright=Ink.Brush("#FFFFCE64");
                var red=Ink.Brush("#F5E61605");
                for(int j=0;j<23;j++)
                {
                    double side=j%3==0?-1:1;
                    double offset=random.Next(29,178);
                    var start=new Point(1240+side*offset,115-offset*(random.NextDouble()*.49-.17));
                    var end=start+new Vector(side*random.Next(5,22),-random.Next(2,10));
                    var path=new StreamGeometry();
                    using(var ctx=path.Open())
                    {
                        ctx.BeginFigure(start,true,true);
                        ctx.LineTo(end,true,true);
                        ctx.LineTo(start+new Vector(0,random.Next(2,5)),true,true);
                    }
                    d.DrawGeometry(red,null,path);
                    if(j%3!=0) d.DrawEllipse(bright,null,start,1.35,1.35);
                }
            });
        }
        static readonly Lazy<DrawingGroup> EmbersA=new Lazy<DrawingGroup>(()=>Sparks(96));
        static readonly Lazy<DrawingGroup> EmbersB=new Lazy<DrawingGroup>(()=>Sparks(37));

        // Animate only retained drawing properties. There is no timer or image
        // decoding on a frame, and static drawing is used for reduced motion.
        static DoubleAnimationUsingKeyFrames Pulse(double seconds,params double[] values)
        {
            var animation=new DoubleAnimationUsingKeyFrames{Duration=TimeSpan.FromSeconds(seconds),
                RepeatBehavior=RepeatBehavior.Forever};
            for(int i=0;i<values.Length;i++)
                animation.KeyFrames.Add(new SplineDoubleKeyFrame(values[i],KeyTime.FromPercent((double)i/(values.Length-1)),
                    new KeySpline(.36,0,.6,1)));
            Timeline.SetDesiredFrameRate(animation,24);
            return animation;
        }
        public static DrawingGroup Create(bool animate)
        {
            var light=new DrawingGroup();
            light.Children.Add(Plume.Value);
            var glow=new DrawingGroup{Opacity=.97};
            glow.Children.Add(Base.Value);
            light.Children.Add(glow);
            var lens=new DrawingGroup{Opacity=.86};
            lens.Children.Add(Blaze.Value);
            light.Children.Add(lens);
            if(animate)
            {
                glow.BeginAnimation(DrawingGroup.OpacityProperty,Pulse(3.9,.98,.88,.99,.95,.85,.98));
                lens.BeginAnimation(DrawingGroup.OpacityProperty,Pulse(3.9,.96,.38,.76,1,.68,.45,.96));
            }
            for(int i=0;i<2;i++)
            {
                var drift=new TranslateTransform();
                var fire=new DrawingGroup{Transform=drift,Opacity=i==0?.88:.42};
                fire.Children.Add(i==0?EmbersA.Value:EmbersB.Value);
                light.Children.Add(fire);
                if(!animate) continue;
                double seconds=i==0?2.3:3.15;
                fire.BeginAnimation(DrawingGroup.OpacityProperty,Pulse(seconds,0,.74,.92,.45,0));
                drift.BeginAnimation(TranslateTransform.XProperty,Pulse(seconds,0,i==0?45:-29));
                drift.BeginAnimation(TranslateTransform.YProperty,Pulse(seconds,0,-47));
            }
            if(!animate) light.Freeze();
            return light;
        }
    }
}
