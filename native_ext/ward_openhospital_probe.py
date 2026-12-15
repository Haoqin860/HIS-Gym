"""Passive reference-only Swing table observer. Rebuild with JDK 21
javac --release 17 -proc:none -g:none WardCells.java. The portable JRE
requires only the embedded, hash-checked Java 17 class.
"""

import base64
import zipfile
import zlib
from hashlib import sha256
from pathlib import Path

from pilot.runner import EpisodeError

SOURCE = r"""
import java.awt.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.Base64;
import javax.swing.*;
import javax.swing.table.*;

public final class WardCells {
    public static void premain(String directory) {
        Path root = Path.of(directory);
        SwingUtilities.invokeLater(() -> new Timer(85, event -> {
            try {
                if (!Files.deleteIfExists(root.resolve("ward.request"))) return;
                StringBuilder packet = new StringBuilder();
                for (Window w : Window.getWindows()) {
                    String name = w.getClass().getSimpleName();
                    if (!w.isShowing() || !w.isActive() ||
                        !name.matches("AdmittedPatientBrowser|Admission(Browser|History|List)|PatientHistory")) continue;
                    walk(w, w, new int[1], packet);
                }
                Path temp = root.resolve("ward.tmp");
                Files.writeString(temp, packet, StandardCharsets.US_ASCII);
                Files.move(temp, root.resolve("ward.response"),
                    StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            } catch (Exception closing) { /* No packet for an unstable frame. */ }
        }).start());
    }

    static void walk(Window w, Component c, int[] next, StringBuilder packet) {
        if (!c.isShowing() || c.getWidth() < 1 || c.getHeight() < 1) return;
        if (c instanceof JTable t) {
            int id = ++next[0];
            JTableHeader header = t.getTableHeader();
            if (header == null || !header.isShowing() || t.isEditing()) return;
            Rectangle viewport = t.getVisibleRect();
            if (viewport.isEmpty()) return;
            for (int j = 0; j < t.getColumnCount(); j++) {
                Rectangle top = header.getHeaderRect(j);
                if (!header.getVisibleRect().contains(top)) continue;
                TableColumn col = header.getColumnModel().getColumn(j);
                TableCellRenderer r = col.getHeaderRenderer();
                if (r == null) r = header.getDefaultRenderer();
                String label = text(r.getTableCellRendererComponent(t,col.getHeaderValue(),false,false,-1,j),top);
                if (label == null) continue;
                String heading = label.toLowerCase(java.util.Locale.ROOT).replaceAll("[^a-z]", "");
                boolean name = w.getClass().getSimpleName().equals("AdmittedPatientBrowser")
                    && heading.matches("name|patient|patientname|fullname|surname|secondname|lastname|familyname");
                if (!name && !heading.matches(".*(code|id|no|number|ward|adm|disch|date|status|prog|inpatient).*"))
                    continue;
                for (int i = Math.max(0,t.rowAtPoint(viewport.getLocation())); i < t.getRowCount(); i++) {
                    Rectangle cell = t.getCellRect(i,j,false);
                    if (cell.y >= viewport.y + viewport.height) break;
                    if (!viewport.contains(cell)) continue;
                    String value = text(t.prepareRenderer(t.getCellRenderer(i,j),i,j),cell);
                    if (value == null) continue;
                    // Match the common synthetic search term ONLY in fully rendered name cells.
                    // No name or truncated text enters the packet.
                    if (name) value = value.matches("(?i).*\\bCensustest\\b.*") ? "match" : "other";
                    Point p = SwingUtilities.convertPoint(t,cell.x+cell.width/2,cell.y+cell.height/2,w);
                    packet.append(w.getClass().getSimpleName()).append('\t').append(id).append('\t')
                          .append(i).append('\t').append(b64(name ? "scope" : label)).append('\t').append(b64(value))
                          .append('\t').append(p.x).append('\t').append(p.y).append('\n');
                }
            }
        } else if (c instanceof Container parent) {
            for (Component child : parent.getComponents()) walk(w,child,next,packet);
        }
    }

    static String text(Component component, Rectangle box) {
        if (!(component instanceof JLabel l) || l.getText() == null) return null;
        String s = l.getText();
        if (s.stripLeading().startsWith("<")) return null;
        FontMetrics metrics = l.getFontMetrics(l.getFont());
        Insets in = l.getInsets();
        Icon icon = l.getIcon();
        if (icon != null && (s.isEmpty() || l.getHorizontalTextPosition() == SwingConstants.CENTER)) return null;
        int extra = icon == null ? 0 : icon.getIconWidth() + l.getIconTextGap();
        return metrics.stringWidth(s) + in.left + in.right + extra <= box.width
            && metrics.getHeight() <= box.height ? s : null;
    }

    static String b64(String s) {
        return Base64.getEncoder().encodeToString(s.getBytes(StandardCharsets.UTF_8));
    }
}
"""

CLASS_SHA = "90f763cde34cbc059193bfe8c1ea3ec87a0191a71bd98990f42659479afd490b"
SOURCE_SHA = "d888edd57041229deb178e395d879e1d28c5f6778bcc45462e825feeb650cf12"
_CODE = (
    b"eNqdWAl4VNd1/o9muTOjC5JGDPDAuzEeCYQMJoJIOEaSBYw9QgQJZBA2PElP6JnZPDNC4Cg72ffNsUjiGJyENK1bQ52xbAfH7hLq"
    b"NE2bNm2TpnX3hu576qTY5Jz3ZuSRNBJ80ffNe/ede7Z77jn/PVfffu3Z5wHcQadCqIJHwavhg59Q+4B51GxOmKnDzT2DD1hDeYJ/"
    b"i52y828ieKINexUCM5h681k7dbgaIVQraI1FWEwIO/MpO908Yies5l1mfpRQlR4htEXjs2XbBuaSGuJzNbSF2eFajTqE2ZXsWIrQ"
    b"GK3E11Cmb/dYKmUOJqy2EJYgorBUYxmWE1YIy7Hm3LgtRuW5J28n7Lxt5QjVdupo+ogVN/NWlrAsWklfw94QVmClwjUa1+K60prN"
    b"8XxzZzqZSaesFIcuaOd6R9Oi3onefpG5QeNG3EQIHLby/fawhIanYjK1SuMWmQry1A7LPjyaV7i1qLrk7N19Yj+E1WjQaMQawmLm"
    b"dog7LHNYPL4p6oagJJKXyaKgy8PhaBLn1xGuW5hTDN2msV6WyKvpGuYYpQ4L9XaNjXiDa36vnbNZZLeTL0uL5p1gCIkD5+zAJmxW"
    b"eKNG68x4TbMQFFtIZvLHRf8WjTskGKK/M50YS6Y602OpvHh+p8ZWtBMWOXESN13Ly6KxeUw34Xaxf5dGF7Zx7IfSqbxpp3Kvb+9M"
    b"CdmqJuzQiOHuche608NWgrC6YoSdsJXxtVUjjm6FnRo92MX7cmURd+9dgmxk7Ap2eGm70avQp7EHewnXLshNqCuLWIqfki63LrAY"
    b"K5EoMTpRvFdjn9gJs567rBFzLJEvzYsnAxoHcJ8bMNfMXjMxxhu7JFpelS6ycHgO4pCCqTGIIcLNV+EEr7CU7eXkspLbGo3PLZe2"
    b"ucb374+VJ8u0Bl6mhRGFwxqjsHk/+s3ssNjiXPHmrWNsYku0klzFNJoLbUEcQUIhqZFCugSlYww+zfH0kClF4N3d09PHIY7PnmLX"
    b"FB7UyEJAKp+Op8d56WbOkoScy13BeABjjOcD95tND90XwDgBovK4xkN4CyGUtTIJc8hqT3Aebq6A1PMCdTlJDpS3arwNb3cxrjNh"
    b"5tjf+hkZ4BCZ9Z14l8K7NU7gPYSaWfNugffayUzC2mkm56TR9KLex6DTPpy083lrmI8Am7ejI5sez0lSKnxA44P4EK/benDMlG2M"
    b"ROemQ8P+AD5C2JFiOxMZV0fp7dBGxhIJZ5Aby7pvi0Fk2Bmys0UmM2knjstQDH9M4+P4BKNa0swPjVqzLZdCyJY/RWhf1xgdYgiY"
    b"sIcnUumJ1Fhy0MpOjHPyTZjDyYlhOzc0OjHMR9JELm/mx3ITmWz68ISdKvrYsK5RAO4zGg/js5wdHDhJg7yd5qoPlyPyrrTtZPlq"
    b"TGqcxOdk39Pj7XmHLvs0m1XOpi/gUYUvajyGU1zdr6+h2znaPUnzGMEX5YqKieLHNb4k0C1e7E6PF3F7Nb6icQZfdelu+QpqGyy3"
    b"vyJuB3lFX9P4ZfwKgY7zLyaUX9X4NaH4R50jUhSf1TiHX+cMmlZcgouGaCx2tfC2Gl/XKOBp1pPhUjCz1ut67ohelZJ5MCWAZ+Rc"
    b"vNPmbTow2GmlcmO5vJXLHxhc1xjAcxw7J0UCOM/DdH7UyspCv6nxgrP0Y/L1Gxq/KV++cWkapJ/5bY1v4QJBcyIetbKlHawMT7FY"
    b"JWqFvHgJ31b4XY3v4Pf4dJydrh1jdsJpMvxmJsOrJjRFrwYWinKO/t8X5X9AuCbauTDjHwrjHwljbH7GAP6Yg5IbSmcsge4/1fgB"
    b"fsg5Odiy8XVcvAJmBfEjfFPhz0u5PR0Pmfiawl/O7O+c3kHA5WX8tcbf4G9dpJoOq9NWNAzMd7r8vcY/4McM9ONm4gihs2y/+u3U"
    b"cHq8rZLkQGzeEEhb/o+z+8S4OWglQriIf9b4F4FXJScnH2ACTf+m8e9C0zlWlInzUc0yAfwnJ9sWmf9vjf8R6Aox2GTzuX5bMu4i"
    b"fqLxf3jFVbUtLclWVw4tQmoTvp9p/D8uuX2AELstNjOUk15jFvcs6SKjo+Q1jcvsj9MRxVI5K19+ioiASxReqtLkIa/rWGxIMG/J"
    b"rK5GqM4Buln4laaAIJQhjUo6az8ke5qQ6OxK52xBzWoKUbUirWmRMNbO1sWxK9rqd+vxItVoqi11rDIh6rabmRCFqV7REk0RWsqO"
    b"VVowY2LO2dLijaDiQREL0nIyFK3QtFKQoGZWJDijEtZIXriu1XSdAxZZByIpjFUhupFuUnSzplV0y4zGo4NbCCmWEPvdlZJDKCs1"
    b"1xCfzbKqONsWpFspqqhBUyPxDeTG6VvY0KiZZVfYZTM1LI2T+82u+fb0bTu4mW9e8TnMRSbZHWrStI6a3c6h43heDs3rovOLNAx0"
    b"hGg9bVB0u6aNxNeR5fM5zftiOaO+tBtQQeSBjgpooGgTJ3b5hvfZSSsbBtEbNbVSG4feHJIk2WVlR9LZpMUw+IaF7qKyR9ZRruLm"
    b"dkcubjP8pwTlqIXu4Ks38fX65mjsCtx86WT+rZra5aruc2ozQJ2citInrMtyg8OHCl/GqUvTNtrO9ZC1cunEUW6dotGrvGaHKEZ3"
    b"K7pHU5y6ueJmsmzjB+/JYr6rWHkrNtJ1jJ0ru0bNWv5+gXFPiHbRmxXt1tRLfeV568Kdm3nuOOdU7sAcRGQVWCl6+jXdK/fHgJ2T"
    b"6By1ArSf0FW5/ZsQci7HMYyWKDvY33T2+IQEtWGiyF4kBugAK3ZimU9mJMnv13RQMjywp/dge29nLKbILOXY9FJ7+CDsychOSeyG"
    b"NA0TB7x6PGvnrVKqjVeMT3lHzBndKxuYGipdVyol/EB8PtuVdzNAbHxRMT1yfJTkLEX2nCV0pjPHXTVBOkIJRUlNKeL7yQ0z+abr"
    b"epqfF9re19Md6zzY3bO3i++s8StJtImJBzVlRX/t7q5d8fbOroNd98Z6+2I7t0sI85rG6CjDWTItqbtvgdjNpM2OTpnRitFRdKyU"
    b"4c4mdB0bsoqr8nYyVHABcSeY5NN+Hkjmq/AiXuHQkW4z43SDit5GqBrgPHkHi1RsAXjRCTM5OGyuKupetX7e+tk7l/k2wu0LBGQ2"
    b"eHQddfq8vYreW/y3V2UWRe/nDmJu4bEDHel0nk8nM8OH1Wh6OFcLf42fPsytDH1E0zvpXbX0McL10YUdYJFPiMgnNb2bTvDXp0P0"
    b"GXpY0Wc1PUKTxX+PuOF1/wHXHHdWzlbNEcZbLlBOtmT513fK96Qo5Dq5g7OOkWpVPJ0+MpZpW/AuO0Ow73jG+sUmXZMLyzbMne00"
    b"E4leRgqOtI6lGOadu6+ArCqeXIq+QLjlqhaq6IvFf+nNz8q9u8uM9dyMVkH+FPdZPvj5hDvOX3WQvgvwNT4NOuswBOkhektx+noW"
    b"ErH6Rs95qCkE42ueRQ0whXqXOSD9rcvseZJ1LwGq+tcUYEyinl/Xe0+hmt83e0/De3bNi1g9WVW15gWsbvWu9RxY5z000NPiN7wF"
    b"RFuVob6FekMVsHYS1UJrnmQZGWxoDRiBAlrk29MSjASF2Haavm6oSLCAN7WGRKzDCBXQeRL+M/SwfG+PBJ/BPVVorTaqC3hzqzb0"
    b"BTic/TI2vELe7/FUCd/9CkZoCsOti4xFF0RFr7HoHB4oIBPOh48WcKx1cWMBEwW8I/zeAt4/iTpjcfjDBXx0Esp7Bl5PS02k5iRq"
    b"mfpJpjpe1HrYBvv96QIemcLnW2ojteL46dP4ieGN1EaCngK+3Fpn1D2FXzICxccTh06xLL5vBIy64nLwIutxBAp40n09ZdSJs2Ej"
    b"LM7isUjNJJYa4fCU41Eg/OwZ+MLf4HmvaH9eHi/6EodcU/x4gj8ap/BbrfVNxWUV8Du1rPi7EX8B33NHtdOjGtH5fdZpLJrCn5RY"
    b"jXD5R/1T+LOSgHz8hXzwjny3/0QtnbnsPxGkM69tP4M2zoKXJ7GRs+DlVp/hK+CvWv2G//kW5WkJRAIRdRrLDX8ksKE12GgE1zZN"
    b"4e9OBFjBjyXhiCb4sR0rl+EyNiCgaJfCCkVvVXhJ8a2eFJqY7RJqFDZdQhVdwk08ehU3KOxWOHgJNyqoS2ji51aerOdfDf/WMJO+"
    b"JFyqvp0fdBk9WFJJOzPya5OrjjmF2SXw8EfC8tJlrqhfRLbKYVWvYMNlrtDQfBoAmfbNnsbPUHUZKxEsn+CKfFnR28kRWgnvjDmp"
    b"3lHYxVL/Hhd6gN+PNL6Ii5OoaXwBF7vXFvBPF7hnfVIGO5sK+NfwfxTwX5MOiWn/W8BPuZQLeLXVt7ZAJDvJVdxUIN9JhJjiPyms"
    b"hv8ClOcMagz/MxQk8MTiQy3K8DJjneF7ipYdkuc1hyLq0BpO1ccZCLwFup7HTzwO1cQFRk+Wth+3Ilh/ScJx8RLCHLDXwBeUsKLl"
    b"ii9ygXt4O5toK9N5OT/AD4vLWwGPA3SLp+iGxnO0ukDsxG2iFLUhOdmmEc/r8NU/Ry37avc0PkubgadpS4HuPFtk5jOtyPwq46jE"
    b"7PHGeup4hu6qwhTtOMko9Rxe2vc07eyeop6dTc+3MDz4Ir4Ig2BHU8S3QaLkVh2jnr9AeyaxSt57J3GNoeppXxFBsNhgTu83Qmul"
    b"CHxcBOfZ0IBjaGfT2nN0n+c8HZqiwf4mpo84dN95Gt3nOUcP9O7znqNM7xTl+jl83WcdHK/BKRpHLR513m44N0PVXkYYfiU59x5J"
    b"J3qfZMyr2Ojki/opQq/AdxmbJEWFh4PP4lxeH2D5pfz+FDz0QfoQ/2T0Ufo4/07yXJjn1vNt9HN8qnyeHqXHYPwcqDkAJw=="
)


def install(session: Path):
    try:
        code = zlib.decompress(base64.b64decode(_CODE, validate=True))
    except (ValueError, zlib.error):
        raise EpisodeError("ward_oh_observer_encoding") from None
    if (
        sha256(code).hexdigest() != CLASS_SHA
        or sha256(SOURCE.encode()).hexdigest() != SOURCE_SHA
        or code[:8] != b"\xca\xfe\xba\xbe\x00\x00\x00="
    ):
        raise EpisodeError("ward_oh_observer_pin")
    jar = session / "ward-cells.jar"
    with zipfile.ZipFile(jar, "x") as archive:
        archive.writestr(
            zipfile.ZipInfo("META-INF/MANIFEST.MF"),
            b"Manifest-Version: 1.0\r\nPremain-Class: WardCells\r\n\r\n",
        )
        archive.writestr(zipfile.ZipInfo("WardCells.class"), code)
    jar.chmod(0o600)
    return jar
