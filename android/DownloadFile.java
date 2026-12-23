package me.i234.benoit08.devarchive;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URI;
import java.net.URLDecoder;
import java.util.Locale;
import java.util.regex.Pattern;

final class DownloadFile {
    static final String ORIGIN = "https://benoit08.i234.me:18443";

    static boolean trusted(String url) {
        if (url == null || !url.startsWith(ORIGIN + "/")) return false;
        try {
            URI uri = URI.create(url);
            return ORIGIN.equals(uri.getScheme() + "://" + uri.getRawAuthority());
        } catch (IllegalArgumentException invalid) {
            return false;
        }
    }

    final String name;
    final String mime;
    final long size;

    DownloadFile(int status, String disposition, String type, long length) throws IOException {
        String marker = "filename*=UTF-8''";
        if (status != 200 || disposition == null || !disposition.startsWith("attachment;")
                || !disposition.contains(marker) || type == null) throw new IOException();
        name = URLDecoder.decode(disposition.substring(disposition.indexOf(marker) + marker.length()), "UTF-8");
        if (name.isEmpty() || name.equals(".") || name.equals("..")
                || name.matches("(?s).*[\\\\/\\p{Cntrl}].*")) throw new IOException();
        String ext = name.substring(name.lastIndexOf('.') + 1).toLowerCase(Locale.ROOT);
        String actual = type.split(";", 2)[0].trim().toLowerCase(Locale.ROOT);
        switch (ext) {
            case "pdf": mime = "application/pdf"; break;
            case "doc": mime = "application/msword"; break;
            case "xls": mime = "application/vnd.ms-excel"; break;
            case "docx": mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"; break;
            case "xlsx": mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"; break;
            default: mime = actual;
        }
        if (actual.equals("text/html") || (!mime.equals(actual) && !actual.equals("application/octet-stream")))
            throw new IOException();
        size = length;
    }

    boolean matches(String display, String type) {
        if (display == null || (!"application/octet-stream".equals(mime) && !mime.equals(type))) return false;
        if (display.equals(name)) return true;
        int dot = name.lastIndexOf('.');
        return dot > 0 && display.matches(Pattern.quote(name.substring(0,dot))
                + " \\([0-9]+\\)" + Pattern.quote(name.substring(dot)));
    }

    static void checkPdf(InputStream input) throws IOException {
        for (char c : "%PDF-".toCharArray()) if (input.read() != c) throw new IOException();
    }

    void copy(InputStream input, OutputStream output) throws IOException {
        long total = 0;
        if (mime.equals("application/pdf")) {
            checkPdf(input);
            output.write("%PDF-".getBytes(java.nio.charset.StandardCharsets.US_ASCII));
            total = 5;
        }
        byte[] buffer = new byte[65536];
        for (int n; (n = input.read(buffer)) != -1;) {
            output.write(buffer, 0, n);
            total += n;
        }
        if (size >= 0 && total != size) throw new IOException();
    }
}
