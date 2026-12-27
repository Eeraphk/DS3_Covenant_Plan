using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace EmberAtlas
{
    // Only numeric local files. No URL lookup, persistent file handles or eager atlas decoding.
    internal static class Icons
    {
        internal static string Folder { get; set; }=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"Art");
        private sealed class Cache
        {
            readonly Dictionary<int,ImageSource> pictures=new Dictionary<int,ImageSource>();
            readonly Queue<int> seen=new Queue<int>();
            readonly int capacity, pixels;
            public Cache(int count,int size) { capacity=count; pixels=size; }
            public ImageSource Get(int id)
            {
                ImageSource image;
                if(pictures.TryGetValue(id,out image)) return image;
                image=Read(id,pixels);
                if(seen.Count==capacity) pictures.Remove(seen.Dequeue());
                seen.Enqueue(id);
                pictures[id]=image;
                return image;
            }
        }
        static readonly Cache small=new Cache(180,112), large=new Cache(12,224);
        internal static ImageSource Thumbnail(int id) => small.Get(id);
        internal static ImageSource Detail(int id) => large.Get(id);

        static readonly byte[] header={137,80,78,71,13,10,26,10, 0,0,0,13,73,72,68,82, 0,0,1,0,0,0,1,0};
        internal static ImageSource Read(int id,int pixels)
        {
            try
            {
                string path=Path.Combine(Folder,id.ToString("x8")+".png");
                if(!File.Exists(path) || (File.GetAttributes(Folder)&FileAttributes.ReparsePoint)!=0 ||
                    (File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0) return null;
                using(var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read))
                {
                    if(stream.Length<64 || stream.Length>1024*1024) return null;
                    foreach(byte value in header) if(stream.ReadByte()!=value) return null; // only 256² PNG
                    stream.Position=0;
                    var bitmap=new BitmapImage();
                    bitmap.BeginInit();
                    bitmap.CacheOption=BitmapCacheOption.OnLoad;
                    bitmap.CreateOptions=BitmapCreateOptions.IgnoreColorProfile;
                    bitmap.DecodePixelWidth=pixels;
                    bitmap.StreamSource=stream;
                    bitmap.EndInit();
                    bitmap.Freeze();
                    return bitmap;
                }
            }
            catch(Exception e) when(e is IOException || e is FormatException || e is NotSupportedException ||
                e is UnauthorizedAccessException || e is ArgumentException || e is InvalidOperationException ||
                e is System.Security.SecurityException || e is COMException) { return null; }
        }
    }

    internal sealed partial class Item
    {
        public ImageSource Thumb => Icons.Thumbnail(IconId);
        public ImageSource Picture => Icons.Detail(IconId);
        public Geometry Glyph => Ink.Icon(Kind==Catalog.Extra?"特殊道具":Group=="盾牌"?"盾牌":Kind);
    }
    internal sealed partial class Entry : INotifyPropertyChanged
    {
        private bool selected;
        public bool TileSelected
        {
            get { return selected; }
            set
            {
                if(selected==value) return;
                selected=value;
                PropertyChanged?.Invoke(this,new PropertyChangedEventArgs(nameof(TileSelected)));
            }
        }
        public event PropertyChangedEventHandler PropertyChanged;
    }
}
