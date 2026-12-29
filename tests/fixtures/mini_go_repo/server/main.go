package main

import "net/http"

func startServer() {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {})
}

func main() {
	startServer()
}
