except WebSocketDisconnect:
            pass
        except RuntimeError:
            if not self.gone:  # reading from a connection that ended while an answer was sent
                raise