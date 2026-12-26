module.exports = {
  daemon: true,
  run: [
    {
      method: "shell.run",
      params: {
        venv: "env",
        env: {
          TALKALIVE_START_MODE: "cpu",
          TALKALIVE_HOST: "127.0.0.1",
          TALKALIVE_PORT: "{{port}}"
        },
        message: [
          "python -m uvicorn runtime.server:app --host 127.0.0.1 --port {{port}}"
        ],
        on: [{
          event: "/http:\\/\\/\\S+/",
          done: true
        }]
      }
    },
    {
      method: "local.set",
      params: {
        url: "{{input.event[0]}}"
      }
    }
  ]
}
