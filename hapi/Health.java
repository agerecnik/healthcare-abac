package healthcare;

import java.net.URI;
import java.net.HttpURLConnection;

public class Health {
    public static void main(String[] args) throws Exception {
        var connection = (HttpURLConnection) URI.create("http://localhost:8080/health").toURL().openConnection();
        connection.setConnectTimeout(2000);
        connection.setReadTimeout(2000);
        if (connection.getResponseCode() != 200) {
            System.exit(1);
        }
    }
}
