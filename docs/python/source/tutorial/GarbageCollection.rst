.. _garbagecollection:

Disabling the garbage collector
===============================

Python releases most objects as soon as their last reference is removed. The garbage collector only exists to find
*reference cycles*: groups of objects that refer to each other. It stops the thread that triggers it, and because it holds
the Global Interpreter Lock, it stops all other Python threads too. A full collection in a robot driver can take ten
milliseconds or more, which is a problem for a control loop with a period of a few milliseconds.

Programs with soft real-time loops, such as robot drivers, can disable the garbage collector. This is safe as long as the
program does not keep creating new reference cycles, since they are never released. The Robot Raconteur module supports
this:

* Services require Robot Raconteur version 1.4.0 or later. Earlier versions leak memory each time a structure is received
  or created using ``NewStructure()``. The leak can be many megabytes per second.
* Clients that connect repeatedly, including subscriptions that reconnect, require version 1.4.1 or later. Earlier
  versions leak a small amount of memory for each connection. Clients that stay connected are not affected.

Disable the garbage collector once the program has finished starting, just before the control loop begins:

.. code:: python

   import gc

   # Load configuration, create the driver, register the service, etc.

   gc.collect()
   gc.freeze()
   gc.disable()

   # Start the control loop

``gc.collect()`` releases the cycles created during startup. ``gc.freeze()`` (Python 3.7 or later) excludes the objects
that exist at this point from future collections, so calling ``gc.collect()`` later, for example while the robot is
stopped, is much faster.

Avoiding reference cycles
-------------------------

The rest of the program, and the other packages it uses, must also avoid creating reference cycles repeatedly. Cycles that
are created once, such as an object that lives as long as the program, are harmless. Common causes of repeated cycles are:

* Creating classes at runtime. Every Python class is a reference cycle. Call ``GetStructureType()`` once and keep the
  result.
* Storing a caught exception in a variable or object that is reachable from the function that caught it. The exception
  refers to its traceback, which refers to the function's variables.
* Objects that refer to their parent, or that store a callback to one of their own methods. Use ``weakref``, or clear the
  reference when the object is no longer needed.

A periodic ``Timer`` needs special care. It keeps its handler after ``Stop()``, because it can be started again. If an
object stores a periodic timer, and the timer's handler refers to the object, the object is never released, even with the
garbage collector enabled. Set the timer to ``None`` after stopping it:

.. code:: python

   self._timer.Stop()
   self._timer = None

Checking for reference cycles
-----------------------------

Run the program for a while with the garbage collector disabled, then see what it finds:

.. code:: python

   import collections
   import gc

   gc.set_debug(gc.DEBUG_SAVEALL)
   gc.collect()
   print(collections.Counter(type(o).__name__ for o in gc.garbage).most_common(10))
   gc.set_debug(0)
   gc.garbage.clear()

The numbers should not increase with the time that the program runs.
