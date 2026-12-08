module.exports = {
  run: [
    {
      method: "shell.run",
      params: {
        venv: "env",
        venv_python: "3.12",
        message: [
          "python -m pip install --upgrade pip",
          "python -m pip install -e ."
        ]
      }
    },
    {
      method: "notify",
      params: {
        html: "<b>TalkAlive is installed!</b><br>Zero GPU and zero model weights are required for Local Rehearsal. Click <b>Start</b> to open the interactive 9-state console."
      }
    }
  ]
}
