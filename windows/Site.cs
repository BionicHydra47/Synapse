using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

internal sealed class InstallSite
{
    public readonly string Root, Versions, Launcher, Owner, Current, Previous, Gate;
    public const string Inventory = "files.sha256";
    public const string Signature = "Synapse Windows Beta 1\n";

    public static void Require(bool valid, string message)
    {
        if (!valid) throw new InvalidDataException(message);
    }

    public static string Hash(Stream input)
    {
        using var sha = SHA256.Create();
        return BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "").ToLowerInvariant();
    }

    public static string Hash(string file)
    {
        using var input = File.OpenRead(file);
        return Hash(input);
    }

    public static void NoLinks(string path)
    {
        for (string p = path; p != null; p = Path.GetDirectoryName(p))
        {
            try { Require((File.GetAttributes(p) & FileAttributes.ReparsePoint) == 0, "目录中有链接，请改用普通本地目录。"); }
            catch (FileNotFoundException) {}
            catch (DirectoryNotFoundException) {}
        }
    }

    public InstallSite(string path)
    {
        Root = Path.GetFullPath(path).TrimEnd('\\');
        string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Synapse");
        Require(Regex.IsMatch(Root, @"^[a-zA-Z]:\\.") &&
                !(Root + "\\").StartsWith(data + "\\", StringComparison.OrdinalIgnoreCase),
                "请选择独立的本地程序目录，避开 Synapse 资料目录。");
        NoLinks(Root);
        Versions = Path.Combine(Root, "versions");
        Launcher = Path.Combine(Root, "Synapse.exe");
        Owner = Path.Combine(Root, ".synapse-install");
        Current = Path.Combine(Root, "current");
        Previous = Path.Combine(Root, "previous");
        Gate = @"Local\Synapse-Windows-" + Hash(new MemoryStream(Encoding.UTF8.GetBytes(Root.ToUpperInvariant())));
    }

    public void CheckRoot()
    {
        foreach (var path in new[] { Owner, Versions, Current, Previous, Launcher }) NoLinks(path);
        Require(File.Exists(Owner) && File.ReadAllText(Owner) == Signature,
                "目录中已有其他内容，请另选空目录或确认原安装位置。");
    }

    public static string Entry(string folder, string name)
    {
        Require(!String.IsNullOrEmpty(name) && name.Split('/').All(
                s => s.Length > 0 && !s.EndsWith(".") && !s.EndsWith(" ") && s.IndexOfAny(Path.GetInvalidFileNameChars()) < 0),
                "安装清单路径无效。");
        string full = Path.Combine(folder, name.Replace('/', '\\'));
        NoLinks(full);
        return full;
    }

    public static string Id(string file)
    {
        string id = File.ReadAllText(file).Trim();
        Require(Regex.IsMatch(id, @"^[0-9a-f]{64}-[0-9a-f]{8}$"), "版本指针无效，请用安装包修复。");
        return id;
    }

    public static Dictionary<string, string> Files(string folder)
    {
        var inventory = Path.Combine(folder, Inventory);
        NoLinks(inventory);
        string digest = Hash(inventory);
        Require(Path.GetFileName(folder).Split('-')[0] == digest, "版本清单损坏。");
        var files = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var line in File.ReadAllLines(inventory))
        {
            Require(Regex.IsMatch(line, @"^[0-9a-f]{64}  .+$"), "程序清单有误。");
            files.Add(Entry(folder, line.Substring(66)), line.Substring(0, 64));
        }
        files.Add(inventory, digest);
        return files;
    }

    public string Verify(string id)
    {
        string folder = Path.Combine(Versions, id);
        var expected = Files(folder);
        foreach (var file in expected)
            Require(Hash(file.Key) == file.Value, "文件校验失败，请用安装包修复。");
        return folder;
    }
}
