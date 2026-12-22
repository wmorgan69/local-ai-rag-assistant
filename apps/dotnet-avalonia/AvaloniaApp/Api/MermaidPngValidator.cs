using System.Buffers.Binary;

namespace AvaloniaApp.Api;

internal static class MermaidPngValidator
{
    private static ReadOnlySpan<byte> Signature => [137, 80, 78, 71, 13, 10, 26, 10];
    public const int MaximumDimension = 2048;
    public const long MaximumPixels = 4_194_304;
    public const int MaximumResponseBytes = 4_194_304;

    public static (int Width, int Height) Validate(byte[] png)
    {
        if (png.Length < 45 || png.Length > MaximumResponseBytes ||
            !png.AsSpan(0, 8).SequenceEqual(Signature))
            throw new InvalidDataException("Renderer response is not a PNG image.");

        var offset = 8;
        var chunks = 0;
        var seenHeader = false;
        var seenData = false;
        var dataEnded = false;
        uint width = 0;
        uint height = 0;
        while (png.Length - offset >= 12)
        {
            if (++chunks > 4096)
                throw new InvalidDataException("Renderer returned too many PNG chunks.");
            var size = BinaryPrimitives.ReadUInt32BigEndian(png.AsSpan(offset, 4));
            if (size > png.Length - offset - 12)
                throw new InvalidDataException("Renderer returned a truncated PNG image.");
            var length = (int)size;
            var type = png.AsSpan(offset + 4, 4);
            var data = png.AsSpan(offset + 8, length);
            var end = offset + length + 12;
            var expectedCrc = BinaryPrimitives.ReadUInt32BigEndian(png.AsSpan(end - 4, 4));
            if (ComputeCrc(png.AsSpan(offset + 4, length + 4)) != expectedCrc)
                throw new InvalidDataException("Renderer returned an invalid PNG checksum.");
            if (!seenHeader)
            {
                if (!type.SequenceEqual("IHDR"u8) || length != 13)
                    throw new InvalidDataException("Renderer returned an invalid PNG header.");
                width = BinaryPrimitives.ReadUInt32BigEndian(data[..4]);
                height = BinaryPrimitives.ReadUInt32BigEndian(data.Slice(4, 4));
                if (width is 0 or > MaximumDimension || height is 0 or > MaximumDimension ||
                    (long)width * height > MaximumPixels)
                    throw new InvalidDataException("Renderer image dimensions exceed the preview limits.");
                var validDepth = data[9] switch
                {
                    0 => data[8] is 1 or 2 or 4 or 8 or 16,
                    2 or 4 or 6 => data[8] is 8 or 16,
                    3 => data[8] is 1 or 2 or 4 or 8,
                    _ => false,
                };
                if (!validDepth || data[10] != 0 || data[11] != 0 || data[12] > 1)
                    throw new InvalidDataException("Renderer returned an invalid PNG format.");
                seenHeader = true;
            }
            else if (type.SequenceEqual("IDAT"u8))
            {
                if (dataEnded)
                    throw new InvalidDataException("Renderer returned non-contiguous PNG data.");
                seenData = true;
            }
            else if (type.SequenceEqual("IEND"u8))
            {
                if (length != 0 || !seenData || end != png.Length)
                    throw new InvalidDataException("Renderer returned an invalid PNG ending.");
                return ((int)width, (int)height);
            }
            else
            {
                if ((type[0] & 0x20) == 0)
                    throw new InvalidDataException("Renderer returned an unsupported PNG chunk.");
                if (seenData)
                    dataEnded = true;
            }
            offset = end;
        }
        throw new InvalidDataException("Renderer returned an incomplete PNG image.");
    }

    private static uint ComputeCrc(ReadOnlySpan<byte> data)
    {
        var crc = uint.MaxValue;
        foreach (var value in data)
        {
            crc ^= value;
            for (var bit = 0; bit < 8; bit++)
                crc = (crc >> 1) ^ (0xedb88320u & (uint)-(int)(crc & 1));
        }
        return ~crc;
    }
}
