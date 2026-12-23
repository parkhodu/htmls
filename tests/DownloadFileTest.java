package me.i234.benoit08.devarchive;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;

public class DownloadFileTest {
    static final String HEADER = "attachment; filename*=UTF-8''";

    static void reject(int status, String name, String type, String bytes, long length) throws Exception {
        try {
            new DownloadFile(status, HEADER + name, type, length).copy(
                new ByteArrayInputStream(bytes.getBytes(StandardCharsets.UTF_8)), new ByteArrayOutputStream());
            throw new AssertionError("Unexpected success");
        } catch (IOException expected) { }
    }

    public static void main(String[] args) throws Exception {
        assert DownloadFile.trusted(DownloadFile.ORIGIN+"/versions/1/original");
        for (String url : new String[]{DownloadFile.ORIGIN+"@other.invalid/",DownloadFile.ORIGIN+"0/",
                DownloadFile.ORIGIN.replace("18443","18444")+"/", "http://localhost/", "content://provider/"})
            assert !DownloadFile.trusted(url);
        DownloadFile pdf = new DownloadFile(200,HEADER+"%ED%95%9C%20%2B.pdf","application/pdf",6);
        assert pdf.name.equals("한 +.pdf");
        assert pdf.matches("한 +.pdf","application/pdf");
        assert pdf.matches("한 + (1).pdf","application/pdf");
        assert !pdf.matches("other.pdf","application/pdf");
        assert !pdf.matches("한 +.pdf","text/html");
        ByteArrayOutputStream result = new ByteArrayOutputStream();
        pdf.copy(new ByteArrayInputStream("%PDF-1".getBytes(StandardCharsets.US_ASCII)),result);
        assert result.toString("US-ASCII").equals("%PDF-1");
        assert new DownloadFile(200,HEADER+"_preview.pdf","application/octet-stream",6).mime.equals("application/pdf");
        for (int code : new int[]{206,302,303,401,403,404,500}) reject(code,"a.pdf","application/pdf","%PDF-1",6);
        reject(200,"a.pdf","text/html","login",5);
        reject(200,"a.pdf","application/pdf","<html>",6);
        reject(200,"a.pdf","application/pdf","%PDF-1",12);
        reject(200,"..%2Fa.pdf","application/pdf","%PDF-1",6);
    }
}
