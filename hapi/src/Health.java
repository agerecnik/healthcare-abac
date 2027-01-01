package healthcare;

import java.net.URI;
import java.net.HttpURLConnection;

public class Health {
    static int port() {
        String value = System.getenv().getOrDefault("SERVER_PORT", "");
        int port = value.matches("[1-9][0-9]{0,4}") ? Integer.parseInt(value) : 0;
        if (port < 1 || port > 65535) {
            throw new IllegalArgumentException("SERVER_PORT must be a port number between 1 and 65535");
        }
        return port;
    }

    public static void main(String[] args) throws Exception {
        var connection = (HttpURLConnection) URI.create("http://127.0.0.1:" + port() + "/health").toURL().openConnection();
        connection.setConnectTimeout(2000);
        connection.setReadTimeout(2000);
        if (connection.getResponseCode() != 200) {
            System.exit(1);
        }
    }
}
